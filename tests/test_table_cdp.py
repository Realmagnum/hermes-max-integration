"""Focused tests for the isolated CDP transport (no real browser required)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import struct
import sys
import types
import zlib
from pathlib import Path

import pytest

from mixins import table_cdp


def _png(width: int = 8, height: int = 6) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"
    pixels = b"".join(b"\0" + b"\xff\x00\x00" * width for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def test_resolver_uses_hermes_pm_without_provisioning(monkeypatch, tmp_path):
    executable = tmp_path / "chromium"
    executable.write_text("stub")
    calls = []
    package = types.ModuleType("hermes_cli")
    package.__path__ = []
    runtime = types.ModuleType("hermes_cli.browser_runtime")
    runtime.chromium_executable = lambda: calls.append("resolve") or str(executable)
    monkeypatch.setitem(sys.modules, "hermes_cli", package)
    monkeypatch.setitem(sys.modules, "hermes_cli.browser_runtime", runtime)

    assert table_cdp._resolve_browser() == str(executable.resolve())
    assert calls == ["resolve"]


def test_core_resolver_failure_does_not_silently_use_another_browser(monkeypatch, tmp_path):
    package = types.ModuleType("hermes_cli")
    package.__path__ = []
    runtime = types.ModuleType("hermes_cli.browser_runtime")
    runtime.chromium_executable = lambda: None
    monkeypatch.setitem(sys.modules, "hermes_cli", package)
    monkeypatch.setitem(sys.modules, "hermes_cli.browser_runtime", runtime)
    browser = tmp_path / "chromium"
    browser.write_text("stub")
    browser.chmod(0o755)
    monkeypatch.setenv("AGENT_BROWSER_EXECUTABLE_PATH", str(browser))
    monkeypatch.setattr(table_cdp.shutil, "which", lambda _: str(browser))
    assert table_cdp._resolve_browser() is None


def test_minimum_core_uses_legacy_browser_override(monkeypatch, tmp_path):
    package = types.ModuleType("hermes_cli")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "hermes_cli", package)
    monkeypatch.delitem(sys.modules, "hermes_cli.browser_runtime", raising=False)
    browser = tmp_path / "chromium"
    browser.write_text("stub")
    browser.chmod(0o755)
    monkeypatch.setenv("AGENT_BROWSER_EXECUTABLE_PATH", str(browser))
    assert table_cdp._resolve_browser() == str(browser.resolve())
    monkeypatch.setenv("AGENT_BROWSER_EXECUTABLE_PATH", "https://example.invalid/chrome")
    assert table_cdp._resolve_browser() is None


def test_explicit_override_must_be_existing_absolute_file(tmp_path):
    executable = tmp_path / "browser"
    executable.write_text("stub")
    executable.chmod(0o755)
    assert table_cdp._resolve_browser(executable) == str(executable)
    assert table_cdp._resolve_browser("http://127.0.0.1:9222") is None
    assert table_cdp._resolve_browser(tmp_path / "missing") is None


@pytest.mark.parametrize("url", [
    "ws://attacker.invalid:9222/devtools/page/1",
    "ws://127.0.0.1:9223/devtools/page/1",
    "wss://127.0.0.1:9222/devtools/page/1",
    "ws://user@127.0.0.1:9222/devtools/page/1",
])
def test_rejects_untrusted_or_wrong_cdp_endpoint(url):
    with pytest.raises(ValueError):
        table_cdp._loopback_websocket_url(url, 9222)


def test_rejects_malformed_and_oversized_png():
    with pytest.raises(ValueError):
        table_cdp._png_dimensions(b"not png")
    with pytest.raises(ValueError):
        table_cdp._png_dimensions(_png(20_000, 1))
    with pytest.raises(ValueError):
        table_cdp._png_dimensions(_png()[:-12])
    corrupt = bytearray(_png())
    corrupt[29] ^= 0xFF
    with pytest.raises(ValueError):
        table_cdp._png_dimensions(bytes(corrupt))


class _FakeProcess:
    pid = 100
    returncode = None


async def _fake_stop_process(_proc):
    return None


class _FakeWebSocket:
    def __init__(self):
        self.commands = []
        self.last = None

    async def send(self, raw):
        message = json.loads(raw)
        self.commands.append(message)
        self.last = message

    async def recv(self):
        method = self.last["method"]
        result = {}
        if method == "Page.getFrameTree":
            result = {"frameTree": {"frame": {"id": "frame"}}}
        elif method == "Runtime.evaluate":
            result = {"result": {"value": {"x": 0, "y": 0, "width": 4, "height": 3, "scrollWidth": 4, "scrollHeight": 3}}}
        elif method == "Page.captureScreenshot":
            result = {"data": base64.b64encode(_png()).decode("ascii")}
        return json.dumps({"id": self.last["id"], "result": result})

    async def close(self):
        return None


def test_render_is_async_loop_safe_atomic_and_blocks_network(monkeypatch, tmp_path):
    websocket = _FakeWebSocket()
    profiles = []
    discovery_calls = []

    async def create_process(*args, **kwargs):
        profile_arg = next(arg for arg in args if arg.startswith("--user-data-dir="))
        profile = Path(profile_arg.split("=", 1)[1])
        profiles.append(profile)
        (profile / "DevToolsActivePort").write_text("32123\n/devtools/browser/fake", encoding="ascii")
        return _FakeProcess()

    async def fake_connect(url, **kwargs):
        assert url == "ws://127.0.0.1:32123/devtools/page/fake"
        return websocket

    monkeypatch.setattr(table_cdp, "_resolve_browser", lambda _path=None: "C:/chromium.exe")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_process)
    monkeypatch.setattr(table_cdp, "_stop_process", _fake_stop_process)
    def discover(*_args):
        discovery_calls.append(1)
        if len(discovery_calls) == 1:
            return []  # Chromium's CDP server may start before its first page.
        return [{"type": "page", "id": "target", "webSocketDebuggerUrl": "ws://127.0.0.1:32123/devtools/page/fake"}]

    monkeypatch.setattr(table_cdp, "_fetch_json", discover)
    monkeypatch.setitem(sys.modules, "websockets", types.SimpleNamespace(connect=fake_connect))

    destination = tmp_path / "render.png"
    destination.write_bytes(b"old image")

    async def run_inside_existing_loop():
        return await table_cdp.render_html_to_png("<div class='wrap'>ok</div>", destination)

    assert asyncio.run(run_inside_existing_loop()) is True
    assert len(discovery_calls) == 2
    assert destination.read_bytes() == _png()
    methods = [entry["method"] for entry in websocket.commands]
    assert "Network.setBlockedURLs" in methods
    assert "Fetch.enable" in methods
    assert "Emulation.setScriptExecutionDisabled" in methods
    launch = next(command for command in websocket.commands if command["method"] == "Page.setDocumentContent")
    assert launch["params"]["frameId"] == "frame"
    assert launch["params"]["html"] == "<div class='wrap'>ok</div>"
    assert not list(tmp_path.glob("*.tmp"))
    assert profiles and not profiles[0].exists()


def test_failure_preserves_existing_output_and_cleans_temp(monkeypatch, tmp_path):
    monkeypatch.setattr(table_cdp, "_resolve_browser", lambda _path=None: None)
    destination = tmp_path / "render.png"
    destination.write_bytes(b"keep")
    assert asyncio.run(table_cdp.render_html_to_png("<html/>", destination)) is False
    assert destination.read_bytes() == b"keep"
    assert list(tmp_path.iterdir()) == [destination]


def test_cancellation_stops_process_and_preserves_output(monkeypatch, tmp_path):
    profiles = []
    stopped = []

    async def create_process(*args, **kwargs):
        profile = Path(next(arg for arg in args if arg.startswith("--user-data-dir=")).split("=", 1)[1])
        profiles.append(profile)
        (profile / "DevToolsActivePort").write_text("32123\n", encoding="ascii")
        return _FakeProcess()

    class HangingWebSocket(_FakeWebSocket):
        async def recv(self):
            await asyncio.Event().wait()

    async def fake_connect(_url, **_kwargs):
        return HangingWebSocket()

    async def fake_stop(proc):
        stopped.append(proc.pid)

    monkeypatch.setattr(table_cdp, "_resolve_browser", lambda _path=None: "C:/chromium.exe")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_process)
    monkeypatch.setattr(table_cdp, "_stop_process", fake_stop)
    monkeypatch.setattr(table_cdp, "_fetch_json", lambda *_args: [{
        "type": "page", "id": "target", "webSocketDebuggerUrl": "ws://127.0.0.1:32123/devtools/page/fake",
    }])
    monkeypatch.setitem(sys.modules, "websockets", types.SimpleNamespace(connect=fake_connect))
    destination = tmp_path / "render.png"
    destination.write_bytes(b"preserve")

    async def run_and_cancel():
        task = asyncio.create_task(table_cdp.render_html_to_png("<html/>", destination))
        while not profiles:
            await asyncio.sleep(0)
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_and_cancel())
    assert destination.read_bytes() == b"preserve"
    assert stopped == [100]
    assert profiles and not profiles[0].exists()
