"""Isolated, Playwright-free Chromium/CDP HTML to PNG transport.

This module is an experiment. It deliberately does not install Chromium or
change the existing table renderer. All failures return ``False`` and leave
an existing destination file untouched.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import shutil
import struct
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

_MAX_HTML_BYTES = 2_000_000
_MAX_PNG_BYTES = 20_000_000
_MAX_DIMENSION = 16_384
_MAX_PIXELS = 40_000_000
_DEFAULT_TIMEOUT = 12.0
_WS_MAX_SIZE = 32_000_000


def _resolve_browser(browser_path: str | os.PathLike[str] | None = None) -> str | None:
    """Return an existing Chromium executable, without provisioning anything.

    Core's read-only PM resolver is authoritative when available. The explicit
    override is a local executable path only; URLs and command strings are not
    accepted. No remote debugging endpoint can be supplied by the caller.
    """
    if browser_path is not None:
        candidate = Path(browser_path).expanduser()
        if not candidate.is_absolute() or not candidate.is_file():
            return None
        if os.name != "nt" and not os.access(candidate, os.X_OK):
            return None
        return str(candidate)

    try:
        from hermes_cli.browser_runtime import chromium_executable
    except ImportError:  # Older supported Core does not expose this resolver.
        chromium_executable = None
    if chromium_executable is not None:
        try:
            found = chromium_executable()
            return str(Path(found).resolve()) if found and Path(found).is_file() else None
        except Exception:
            logger.debug("Hermes Core Chromium resolver failed", exc_info=True)
            return None

    # Compatibility for minimum Core versions predating browser_runtime.
    # The legacy Core browser tool uses this variable for an explicit binary.
    legacy_override = os.environ.get("AGENT_BROWSER_EXECUTABLE_PATH", "").strip()
    if legacy_override:
        candidate = Path(legacy_override).expanduser()
        return str(candidate.resolve()) if candidate.is_absolute() and candidate.is_file() else None
    # Discover only a local command; never use a configured URL or profile.
    for name in (("chromium", "chromium-browser") if os.name != "nt" else ("chrome.exe", "chromium.exe")):
        found = shutil.which(name)
        if found and Path(found).is_file():
            return str(Path(found).resolve())
    return None


def _loopback_websocket_url(value: Any, port: int) -> str:
    if not isinstance(value, str):
        raise TypeError("missing CDP websocket URL")
    parsed = urlsplit(value)
    if (parsed.scheme != "ws" or parsed.hostname not in {"127.0.0.1", "::1"}
            or parsed.port != port or parsed.username or parsed.password):
        raise ValueError("CDP websocket URL is not the expected loopback endpoint")
    return value


def _png_dimensions(png: bytes) -> tuple[int, int]:
    if len(png) < 57 or png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("invalid PNG header")
    offset = 8
    width = height = 0
    saw_ihdr = saw_idat = saw_iend = False
    while offset + 12 <= len(png):
        length = struct.unpack(">I", png[offset:offset + 4])[0]
        end = offset + 12 + length
        if end > len(png):
            raise ValueError("truncated PNG chunk")
        kind = png[offset + 4:offset + 8]
        payload = png[offset + 8:offset + 8 + length]
        checksum = struct.unpack(">I", png[offset + 8 + length:end])[0]
        if (binascii.crc32(kind + payload) & 0xFFFFFFFF) != checksum:
            raise ValueError("invalid PNG chunk checksum")
        if kind == b"IHDR":
            if saw_ihdr or offset != 8 or length != 13:
                raise ValueError("invalid PNG IHDR")
            width, height = struct.unpack(">II", payload[:8])
            saw_ihdr = True
        elif kind == b"IDAT":
            if not saw_ihdr or saw_iend:
                raise ValueError("invalid PNG IDAT order")
            saw_idat = True
        elif kind == b"IEND":
            if length != 0 or not saw_idat or end != len(png):
                raise ValueError("invalid PNG IEND")
            saw_iend = True
            break
        offset = end
    if not (saw_ihdr and saw_idat and saw_iend):
        raise ValueError("incomplete PNG")
    if not width or not height or width > _MAX_DIMENSION or height > _MAX_DIMENSION:
        raise ValueError("PNG dimensions exceed limits")
    if width * height > _MAX_PIXELS:
        raise ValueError("PNG pixel count exceeds limit")
    # Pillow is already a renderer dependency in this plugin. verify() checks
    # the compressed image data without allocating the decoded raster.
    import io

    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(png)) as image:
            if image.format != "PNG" or image.size != (width, height):
                raise ValueError("PNG decoder disagrees with header")
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("PNG data failed decoder validation") from exc
    return width, height


def _fetch_json(url: str, timeout: float) -> Any:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if response.status != 200:
            raise OSError("CDP discovery failed")
        data = response.read(1_000_001)
        if len(data) > 1_000_000:
            raise ValueError("CDP discovery response too large")
        return json.loads(data)


async def _stop_process(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if os.name == "nt":
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/PID", str(proc.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            await asyncio.wait_for(killer.wait(), 3)
        else:
            import signal

            os.killpg(proc.pid, signal.SIGTERM)
        await asyncio.wait_for(proc.wait(), 3)
        if os.name != "nt":
            # The Chromium browser process can exit before its renderer
            # children. The process group belongs only to this invocation.
            import signal

            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    except (ProcessLookupError, TimeoutError, OSError):
        if proc.returncode is None:
            proc.kill()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                pass


async def _cleanup_profile(profile: tempfile.TemporaryDirectory[str], *, timeout: float = 4.0) -> None:
    """Remove our own temporary profile after Chromium releases its file handles.

    On Windows taskkill/wait can finish before a terminated child has closed a
    cache file. Retry deletion only for this TemporaryDirectory and only for a
    bounded period; never identify or stop browsers by executable/profile name.
    """
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        try:
            cleanup = asyncio.create_task(asyncio.to_thread(profile.cleanup))
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                # Do not start a second cleanup while the worker is still
                # removing the same profile after cancellation.
                try:
                    await cleanup
                except OSError:
                    pass
                raise
            return
        except OSError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            await asyncio.sleep(min(0.1, remaining))


class _CDP:
    def __init__(self, websocket: Any):
        self.websocket = websocket
        self.sequence = 0

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.sequence += 1
        message_id = self.sequence
        await self.websocket.send(json.dumps({"id": message_id, "method": method, "params": params or {}}))
        while True:
            message = json.loads(await self.websocket.recv())
            # Fail every intercepted request closed. Events may arrive between
            # command replies; never let an HTML-controlled URL proceed.
            if message.get("method") == "Fetch.requestPaused":
                request_id = message.get("params", {}).get("requestId")
                if isinstance(request_id, str):
                    await self.websocket.send(json.dumps({
                        "id": self.sequence + 1,
                        "method": "Fetch.failRequest",
                        "params": {"requestId": request_id, "errorReason": "BlockedByClient"},
                    }))
                    self.sequence += 1
                continue
            if message.get("id") != message_id:
                continue
            if "error" in message:
                raise RuntimeError(f"CDP command failed: {method}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise TypeError(f"CDP command returned malformed result: {method}")
            return result


async def render_html_to_png(
    html: str,
    output_path: str | os.PathLike[str],
    *,
    browser_path: str | os.PathLike[str] | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
    max_html_bytes: int = _MAX_HTML_BYTES,
    max_png_bytes: int = _MAX_PNG_BYTES,
    max_dimension: int = _MAX_DIMENSION,
) -> bool:
    """Render trusted-builder HTML in a disposable sandboxed Chromium process.

    The function is safe to await from any active asyncio loop. On success it
    atomically replaces ``output_path``; on failure it returns ``False`` and
    preserves any existing file. It never consumes a caller-provided endpoint.
    """
    destination = Path(output_path)
    proc: asyncio.subprocess.Process | None = None
    websocket = None
    temp_output: Path | None = None
    profile_context: tempfile.TemporaryDirectory[str] | None = None
    deadline = time.monotonic() + max(0.1, min(float(timeout), 60.0))
    try:
        if not isinstance(html, str) or len(html.encode("utf-8")) > min(max_html_bytes, _MAX_HTML_BYTES):
            return False
        dimension_limit = min(max_dimension, _MAX_DIMENSION)
        if max_png_bytes < 24 or dimension_limit < 1:
            return False
        executable = _resolve_browser(browser_path)
        if not executable:
            return False
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp_output = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")

        profile_context = tempfile.TemporaryDirectory(prefix="hermes-table-cdp-")
        profile_dir = profile_context.name
        profile = Path(profile_dir)
        active_port = profile / "DevToolsActivePort"
        args = [
            executable, "--headless=new", "--disable-gpu", "--disable-background-networking",
            "--disable-sync", "--metrics-recording-only", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", "--disable-breakpad",
            "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
            f"--user-data-dir={profile}", "about:blank",
        ]
        kwargs: dict[str, Any] = {
            "stdout": asyncio.subprocess.DEVNULL,
            "stderr": asyncio.subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kwargs["start_new_session"] = True
        proc = await asyncio.wait_for(
            asyncio.create_subprocess_exec(*args, **kwargs),
            timeout=max(0.1, deadline - time.monotonic()),
        )

        port: int | None = None
        while time.monotonic() < deadline:
            if proc.returncode is not None:
                raise RuntimeError("Chromium exited before CDP startup")
            try:
                lines = active_port.read_text(encoding="ascii").splitlines()
                port = int(lines[0])
                if not 1 <= port <= 65535:
                    raise ValueError("invalid ephemeral CDP port")
                break
            except (OSError, ValueError, IndexError):
                await asyncio.sleep(0.05)
        if port is None:
            raise TimeoutError("Chromium CDP startup timeout")

        endpoint = f"http://127.0.0.1:{port}/json/list"
        target = None
        while time.monotonic() < deadline:
            if proc.returncode is not None:
                raise RuntimeError("Chromium exited before page target appeared")
            try:
                targets = await asyncio.to_thread(_fetch_json, endpoint, min(0.5, max(0.05, deadline - time.monotonic())))
                if isinstance(targets, list):
                    target = next((item for item in targets if isinstance(item, dict) and item.get("type") == "page"), None)
                if target is not None:
                    break
            except (OSError, ValueError, urllib.error.URLError):
                pass
            await asyncio.sleep(0.05)
        else:
            raise TimeoutError("CDP target discovery timeout")
        if target is None:
            raise TimeoutError("CDP page target missing")
        ws_url = _loopback_websocket_url(target.get("webSocketDebuggerUrl"), port)

        import websockets

        websocket = await asyncio.wait_for(
            websockets.connect(ws_url, open_timeout=min(3.0, max(0.1, deadline - time.monotonic())),
                               close_timeout=1, max_size=_WS_MAX_SIZE),
            timeout=max(0.1, deadline - time.monotonic()),
        )
        cdp = _CDP(websocket)

        async def cdp_call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("CDP render timeout")
            return await asyncio.wait_for(cdp.call(method, params), timeout=remaining)

        await cdp_call("Page.enable")
        await cdp_call("Network.enable")
        await cdp_call("Network.setBlockedURLs", {"urls": ["*"]})
        await cdp_call("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
        # about:blank plus an in-memory document avoids file:// and remote navigation.
        await cdp_call("Emulation.setScriptExecutionDisabled", {"value": True})
        frame_tree = await cdp_call("Page.getFrameTree")
        frame_id = frame_tree.get("frameTree", {}).get("frame", {}).get("id")
        if not isinstance(frame_id, str) or not frame_id:
            raise ValueError("CDP main frame missing")
        await cdp_call("Page.setDocumentContent", {"frameId": frame_id, "html": html})
        metrics_result = await cdp_call("Runtime.evaluate", {
            "expression": "(() => { const e=document.querySelector('.wrap'); if(!e) return null; const r=e.getBoundingClientRect(); return {x:r.x,y:r.y,width:r.width,height:r.height,scrollWidth:e.scrollWidth,scrollHeight:e.scrollHeight}; })()",
            "returnByValue": True,
        })
        remote = metrics_result.get("result", {})
        metrics = remote.get("value") if isinstance(remote, dict) else None
        if not isinstance(metrics, dict):
            raise TypeError("table wrapper missing")
        width = max(metrics["width"], metrics["scrollWidth"])
        height = max(metrics["height"], metrics["scrollHeight"])
        scale = 2
        if width <= 0 or height <= 0 or width * scale > dimension_limit or height * scale > dimension_limit or width * height * scale * scale > _MAX_PIXELS:
            raise ValueError("render dimensions exceed limits")
        screenshot = await cdp_call("Page.captureScreenshot", {
            "format": "png", "fromSurface": True, "captureBeyondViewport": True,
            "clip": {"x": metrics["x"], "y": metrics["y"], "width": width, "height": height, "scale": scale},
        })
        encoded = screenshot.get("data")
        if not isinstance(encoded, str):
            raise TypeError("missing screenshot data")
        png = base64.b64decode(encoded, validate=True)
        if len(png) > min(max_png_bytes, _MAX_PNG_BYTES):
            raise ValueError("PNG exceeds byte limit")
        png_width, png_height = _png_dimensions(png)
        if png_width > dimension_limit or png_height > dimension_limit:
            raise ValueError("PNG dimensions exceed configured limit")
        with temp_output.open("xb") as output:
            output.write(png)
            output.flush()
            os.fsync(output.fileno())
        if websocket is not None:
            await asyncio.wait_for(websocket.close(), timeout=1.5)
            websocket = None
        if proc is not None:
            await asyncio.shield(_stop_process(proc))
            proc = None
        await _cleanup_profile(profile_context)
        profile_context = None
        os.replace(temp_output, destination)
        temp_output = None
        return True
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # Fail closed; caller owns fallback behavior.
        logger.warning("CDP HTML-to-PNG render failed: %s", type(exc).__name__)
        logger.debug("CDP HTML-to-PNG diagnostics", exc_info=True)
        return False
    finally:
        if websocket is not None:
            try:
                await asyncio.wait_for(websocket.close(), timeout=1.5)
            except BaseException:
                logger.debug("CDP websocket cleanup failed", exc_info=True)
        if proc is not None:
            try:
                await asyncio.shield(_stop_process(proc))
            except BaseException:
                logger.debug("CDP process cleanup failed", exc_info=True)
        if profile_context is not None:
            try:
                await asyncio.shield(_cleanup_profile(profile_context))
            except OSError:
                logger.warning("CDP temporary profile cleanup failed", exc_info=True)
        if temp_output is not None:
            try:
                temp_output.unlink(missing_ok=True)
            except OSError:
                logger.debug("CDP temporary output cleanup failed", exc_info=True)
