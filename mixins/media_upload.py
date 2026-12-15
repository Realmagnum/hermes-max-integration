from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from gateway.platforms.base import SendResult

from .base import MaxBaseMixin, safe_url_for_log
from .media_diagnostics import (
    identify_media_source,
    media_begin,
    media_event,
    trace_adapter_send,
    trace_adapter_upload,
)
from .media_readiness import send_ready_attachment
from .upload_stream import async_check_upload, post_file, upload_timeout

try:
    from ..media_caption import media_caption
except (ImportError, ValueError):  # Legacy flat mixins import used by existing checks.
    from media_caption import media_caption

try:
    from ..ssl_support import get_max_ssl_context
except (ImportError, ValueError):
    from ssl_support import get_max_ssl_context

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────

MAX_API_BASE = "https://platform-api2.max.ru"

# Audio containers the Max CDN accepts for type=audio attachments.
# Verified: ogg/opus (native voice) and mp3 (edge TTS delivered fine).
# Anything else (wav, flac, m4a, ...) is transcoded to Ogg/Opus before
# upload so the delivery does not depend on what the TTS provider emits.
_AUDIO_PASSTHROUGH_CONTAINERS = frozenset({"ogg", "mp3"})

# SSRF allowlist for file upload CDNs (used by both adapter and standalone sender)
_ALLOWED_UPLOAD_HOSTS = frozenset({
    "platform-api2.max.ru",
    "platform-api.max.ru",
    "cdn.max.ru",
    "storage.max.ru",
    "upload.max.ru",
    "iu.oneme.ru",
    "fu.oneme.ru",
})


def _safe_url_for_log(url: str) -> str:
    """Strip credentials and query parameters from a URL for logging."""
    return safe_url_for_log(url)


# ── Audio container normalization ────────────────────────────────────────
# TTS providers emit whatever format they emit (wav, mp3, ogg, flac, ...).
# The Max CDN rejects some containers (wav → 415), so normalize the file
# to a Max-accepted container before upload. Idempotent: already-accepted
# containers (ogg, mp3) pass through untouched; anything else is
# transcoded to Ogg/Opus via ffmpeg in place.


def _sniff_audio_container(path: str) -> str:
    """Return container id ('ogg', 'mp3', 'wav', 'flac', 'm4a') or 'unknown'."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
    except OSError:
        return "unknown"
    if head.startswith(b"OggS"):
        return "ogg"
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "mp3"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"fLaC"):
        return "flac"
    if head[4:8] == b"ftyp":
        return "m4a"
    return "unknown"


def _transcode_to_opus_ogg(src: str, dst: str) -> bool:
    """Transcode *src* to Ogg/Opus at *dst* using ffmpeg. Returns success."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        media_event("normalize", "error")
        return False
    try:
        proc = subprocess.run(
            [ffmpeg, "-y", "-i", src, "-c:a", "libopus", "-b:a", "48k", dst],
            capture_output=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            media_event("normalize", "error")
            return False
        return os.path.exists(dst) and os.path.getsize(dst) > 0
    except Exception:  # noqa: BLE001 — normalization must never break delivery
        media_event("normalize", "error")
        return False


def normalize_audio_for_max(path: str, *, output_dir: str | None = None) -> str:
    """Return a path whose audio container the Max CDN accepts.

    Idempotent: ogg/mp3 pass through unchanged (same file, same bytes);
    other containers are transcoded to a NEW ``normalized.ogg`` inside the
    caller-owned private ``output_dir``. When ``output_dir`` is omitted, a
    unique private directory is created instead of writing next to the
    original (never overwrite or follow a user-controlled sibling path).
    The owner retains the directory until conversion/upload completes and
    removes it afterwards. On any failure the original file is left untouched
    and returned, and a partial output is removed.
    """
    container = _sniff_audio_container(path)
    if container in _AUDIO_PASSTHROUGH_CONTAINERS or container == "unknown":
        return path

    if output_dir is None:
        output_dir = tempfile.mkdtemp(prefix="max-audio-")
        if os.name != "nt":
            os.chmod(output_dir, 0o700)
    dst = Path(output_dir) / "normalized.ogg"
    try:
        if not _transcode_to_opus_ogg(path, str(dst)):
            try:
                dst.unlink(missing_ok=True)
            except OSError:
                pass
            return path
        return str(dst)
    except Exception:  # noqa: BLE001 — normalization must never break delivery
        media_event("normalize", "error")
        try:
            dst.unlink(missing_ok=True)
        except OSError:
            pass
        return path


def _normalize_with_source(path, output_dir: str):
    identify_media_source(path)
    return normalize_audio_for_max(path, output_dir=output_dir)


class MediaUploadMixin(MaxBaseMixin):
    """
    Mixin for CDN file upload and send logic.

    Provides two-step upload (POST /uploads -> PUT file via multipart -> token -> send)
    with retry for CDN processing delays.
    """

    @trace_adapter_send
    async def _upload_send(
        self, chat_id: str, file_path: str, mtype: str,
        caption: str, reply_to: str | None,
    ) -> SendResult:
        """Upload file then send as attachment.

        Upload once, then retry only an explicit HTTP 400 attachment.not.ready.
        Keep the first 2/4s waits, then cap backoff at 16s, within a total
        readiness budget (including POST time). Ambiguous sends are never retried.
        """
        if not self._http_client:
            return SendResult(success=False, error="Not connected")

        # Emit chat action indicator so the user sees immediate feedback while uploading
        action_map = {
            "image": "sending_photo",
            "video": "sending_video",
            "audio": "sending_audio",
            "file": "sending_file",
        }
        action = action_map.get(mtype, "sending_file")
        try:
            await self.send_action(chat_id, action)
        except Exception:  # noqa: BLE001, S110 — cosmetic action failure must not add log noise.
            pass

        artifact_dir: tempfile.TemporaryDirectory[str] | None = None
        source_path = file_path
        try:
            # Normalize audio to a Max-accepted container regardless of what the
            # TTS provider emitted (wav/flac/m4a are rejected by the CDN with 415).
            if mtype == "audio":
                media_begin("normalize")
                artifact_dir = tempfile.TemporaryDirectory(prefix="max-audio-")
                conversion = asyncio.create_task(asyncio.to_thread(
                    _normalize_with_source, file_path, artifact_dir.name,
                ))
                try:
                    file_path = await asyncio.shield(conversion)
                except asyncio.CancelledError:
                    # The worker cannot be stopped safely; keep the temp
                    # directory alive until it finishes, then propagate.
                    while not conversion.done():
                        try:
                            await asyncio.shield(conversion)
                        except asyncio.CancelledError:
                            continue
                    raise

            token = await self._upload(file_path, mtype)
            if not token:
                return SendResult(success=False, error="Upload failed")

            body: dict[str, Any] = {
                "text": media_caption(caption, source_path),
                "attachments": [{"type": mtype, "payload": {"token": token}}],
            }
            if reply_to:
                body["link"] = {"type": "REPLY", "mid": reply_to}

            return await self._send_attachment_body(chat_id, body)
        finally:
            if artifact_dir is not None:
                artifact_dir.cleanup()

    async def _send_attachment_body(self, chat_id: str, body: dict[str, Any]) -> SendResult:
        """Send a validated attachment body; ambiguous effects are not repeated."""
        params = self._apply_link_preview_param(self._resolve_recipient_params(chat_id))
        if self._is_quiet_hours():
            body = {**body, "notify": False}
        client = await self._ensure_http_client()
        await self._acquire_rate_limit(chat_id)
        result = await send_ready_attachment(
            client, f"{MAX_API_BASE}/messages", params, body,
            self._media_ready_attempts, self._media_ready_timeout,
            on_transport_error=lambda exc: self._note_transport_failure(exc, client),
        )
        if result.success:
            try:
                rec = result.raw_response.get("message", {}).get("recipient", {})
                resp_cid = rec.get("chat_id")
                resp_uid = rec.get("user_id") or params.get("user_id")
                if resp_cid and resp_uid:
                    self._remember_dm(resp_cid, resp_uid)
            except Exception:  # noqa: BLE001 — post-send parsing must never replay
                media_event("send", "error")
                return SendResult(success=False, error="Upload-send failed (see logs)", retryable=False)
        return result

    @trace_adapter_upload
    async def _upload(self, file_path: str, media_type: str) -> str | None:
        """Two-step upload: get upload URL -> POST file (multipart) -> return token."""
        import aiohttp as _aiohttp

        media_begin("admission")
        try:
            file_size = await async_check_upload(file_path, media_type)
        except (OSError, ValueError):
            return None

        diagnostic_stage = "upload_url"
        client = None
        try:
            # Step 1: get upload URL
            media_begin("upload_url")
            client = await self._ensure_http_client()
            resp = await client.post(f"{MAX_API_BASE}/uploads", params={"type": media_type})
            media_event("upload_url", "success" if resp.status_code == 200 else "error", status=resp.status_code, attempt=1)
            if resp.status_code != 200:
                return None
            data = resp.json()
            upload_url = data.get("url")
            if not upload_url:
                return None

            # audio/video: token comes from POST /uploads response itself
            # file/image: token comes from CDN upload response
            upload_token = data.get("token") if media_type in ("audio", "video") else None

            # SECURITY: Only upload to known Max/Cdn domains (SSRF prevention).
            # If the API returns an unexpected URL, refuse to connect.
            parsed = urlparse(upload_url)
            if parsed.hostname and (
                parsed.hostname in _ALLOWED_UPLOAD_HOSTS
                or parsed.hostname.endswith(".max.ru")
                or parsed.hostname.endswith(".oneme.ru")
                or parsed.hostname.endswith(".okcdn.ru")
            ):
                pass  # Safe — within Max infrastructure
            else:
                media_event("upload_url", "rejected")
                return None

            # Step 2: upload file to the URL (use aiohttp for multipart)
            diagnostic_stage = "cdn"
            media_begin("cdn")
            connector = _aiohttp.TCPConnector(ssl=get_max_ssl_context())
            async with _aiohttp.ClientSession(connector=connector, timeout=_aiohttp.ClientTimeout(total=upload_timeout(file_size), sock_connect=30, sock_read=120)) as session:
                status, upload_data = await post_file(session, upload_url, file_path, media_type, admitted=file_size)
                media_event("cdn", "success" if status == 200 else "error", status=status, attempt=1)
                if status != 200:
                    return None
                if upload_token:
                    return upload_token
                token = upload_data.get("token")
                if not token and isinstance(upload_data.get("photos"), dict):
                    first = next(iter(upload_data["photos"].values()), {})
                    token = first.get("token") if isinstance(first, dict) else None
                return token if isinstance(token, str) and token else None
        except Exception as exc:  # noqa: BLE001 — adapter must not crash on transport/API errors
            media_event(diagnostic_stage, "error", attempt=1)
            # No second INFO+ record here: the media-diagnostics row above is the
            # single final record, and exception text can carry private CDN URLs.
            # Rotate the client on a connection-level failure (the dead pool would
            # fail every later request too); the next send logs the rebuild.
            self._note_transport_failure(exc, client)
            logger.debug("MAX: upload %s failed: %s", diagnostic_stage, type(exc).__name__)
            return None
