from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from gateway.platforms.base import SendResult

from .base import MaxBaseMixin, _message_recipient_params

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
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB
UPLOAD_DELAY = 2.0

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
    """Strip credentials from URL for logging."""
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return "[invalid-url]"
    path = parsed.path or "/"
    return f"{parsed.scheme}://{parsed.netloc}{path}"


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
        logger.warning("MAX: ffmpeg not found — cannot normalize audio %s", src)
        return False
    try:
        proc = subprocess.run(
            [ffmpeg, "-y", "-i", src, "-c:a", "libopus", "-b:a", "48k", dst],
            capture_output=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            logger.warning(
                "MAX: ffmpeg normalize failed for %s: %s",
                src, proc.stderr.decode("utf-8", "replace")[-300:],
            )
            return False
        return os.path.exists(dst) and os.path.getsize(dst) > 0
    except Exception as e:  # noqa: BLE001 — normalization must never break delivery
        logger.warning("MAX: ffmpeg normalize error for %s: %s", src, e)
        return False


def normalize_audio_for_max(path: str, *, output_dir: str | None = None) -> str:
    """Return a path whose audio container the Max CDN accepts.

    Idempotent: ogg/mp3 pass through unchanged (same file, same bytes);
    other containers are transcoded to a NEW ``.ogg`` file next to the
    source, or into the caller-owned ``output_dir`` when supplied. The
    output directory must be private and retained until conversion completes.
    (The CDN decides the format from the uploaded filename, so the
    extension must be honest — an in-place transcode of a ``.wav`` path
    still 415s). On any failure the original file is left untouched and
    returned, so the caller can still try.
    """
    container = _sniff_audio_container(path)
    if container in _AUDIO_PASSTHROUGH_CONTAINERS or container == "unknown":
        return path

    src = Path(path)
    # Typed callers own a private temporary directory: never overwrite a sibling.
    dst = Path(output_dir) / "normalized.ogg" if output_dir is not None else src.with_suffix(".ogg")
    try:
        if not _transcode_to_opus_ogg(path, str(dst)):
            return path
        logger.info("MAX: normalized audio %s (%s -> %s)", path, container, dst)
        return str(dst)
    except Exception as e:  # noqa: BLE001 — normalization must never break delivery
        logger.warning("MAX: audio normalization error for %s: %s", path, e)
        try:
            if dst.exists():
                dst.unlink()
        except OSError:
            pass
        return path


class MediaUploadMixin(MaxBaseMixin):
    """
    Mixin for CDN file upload and send logic.

    Provides two-step upload (POST /uploads -> PUT file via multipart -> token -> send)
    with retry for CDN processing delays.
    """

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
        except Exception as exc:  # noqa: BLE001 — action failure must not block media delivery
            logger.debug("Failed to send action %s: %s", action, exc)

        # Normalize audio to a Max-accepted container regardless of what the
        # TTS provider emitted (wav/flac/m4a are rejected by the CDN with 415).
        if mtype == "audio":
            file_path = await asyncio.to_thread(normalize_audio_for_max, file_path)

        token = await self._upload(file_path, mtype)
        if not token:
            return SendResult(success=False, error="Upload failed")

        body: dict[str, Any] = {
            "text": media_caption(caption, file_path),
            "attachments": [{"type": mtype, "payload": {"token": token}}],
        }
        if reply_to:
            body["link"] = {"type": "REPLY", "mid": reply_to}

        return await self._send_attachment_body(chat_id, body)

    async def _send_attachment_body(self, chat_id: str, body: dict[str, Any]) -> SendResult:
        """Send a validated attachment body; ambiguous effects are not repeated."""
        params = _message_recipient_params(chat_id)
        if ":" not in chat_id and "user_id" in params:
            params["user_id"] = self._dm_user_ids.get(chat_id, params["user_id"])
        max_attempts = self._media_ready_attempts
        deadline = asyncio.get_running_loop().time() + self._media_ready_timeout
        for attempt in range(max_attempts):
            try:
                remaining = deadline - asyncio.get_running_loop().time()
                delay = min(2.0 * (2 ** (attempt - 1)), 16.0) if attempt else 0
                if remaining <= delay:
                    break
                if delay:
                    await asyncio.sleep(delay)
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                # A timeout may mean MAX accepted the POST: do not resend it.
                resp = await asyncio.wait_for(
                    self._http_client.post(f"{MAX_API_BASE}/messages", params=params, json=body),
                    timeout=remaining,
                )
                resp.raise_for_status()
                d = resp.json()
                rec = d.get("message", {}).get("recipient", {})
                resp_cid = rec.get("chat_id")
                resp_uid = rec.get("user_id") or params.get("user_id")
                if resp_cid and resp_uid:
                    self._remember_dm(resp_cid, resp_uid)
                mid = str((d.get("message", {}).get("body", {}) or {}).get("mid", ""))
                return SendResult(success=True, message_id=mid, raw_response=d)
            except httpx.HTTPStatusError as e:
                code = "unavailable"
                try:
                    err_body = e.response.json()
                    raw_code = err_body.get("code") if isinstance(err_body, dict) else None
                    # Never log arbitrary response text, URLs, tokens or API messages.
                    code = "attachment.not.ready" if raw_code == "attachment.not.ready" else "other"
                except (ValueError, TypeError):
                    code = "invalid-json"
                if (e.response.status_code == 400 and code == "attachment.not.ready"
                        and attempt + 1 < max_attempts):
                    logger.info("MAX: upload not ready (attempt %d/%d), retrying…", attempt + 1, max_attempts)
                    continue
                logger.error("MAX: _upload_send failed: status=%d code=%s attempts=%d", e.response.status_code, code, attempt + 1)
                return SendResult(success=False, error="Upload-send failed (see logs)", retryable=False)
            except Exception as e:  # noqa: BLE001 — ambiguous send must not be repeated
                logger.error("MAX: _upload_send failed: error_type=%s attempts=%d", type(e).__name__, attempt + 1)
                return SendResult(success=False, error="Upload-send failed (see logs)", retryable=False)

        logger.error("MAX: _upload_send failed: code=attachment.not.ready readiness budget exhausted")
        return SendResult(success=False, error="Upload-send failed: attachment readiness budget exhausted", retryable=False)

    async def _upload(self, file_path: str, media_type: str) -> str | None:
        """Two-step upload: get upload URL -> POST file (multipart) -> return token."""
        import aiohttp as _aiohttp

        fp = Path(file_path)
        if not fp.exists() or fp.stat().st_size > MAX_FILE_SIZE:
            return None

        try:
            # Step 1: get upload URL
            resp = await self._http_client.post(f"{MAX_API_BASE}/uploads", params={"type": media_type})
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
                logger.warning(
                    "MAX: upload URL rejected (not in Max domain): %s",
                    _safe_url_for_log(upload_url),
                )
                return None

            # Step 2: upload file to the URL (use aiohttp for multipart)
            connector = _aiohttp.TCPConnector(ssl=get_max_ssl_context())
            async with _aiohttp.ClientSession(connector=connector, timeout=_aiohttp.ClientTimeout(total=120)) as session:
                # Read file bytes off the event loop (ASYNC230); 50MB cap
                # means loading into memory is acceptable here.
                file_bytes = await asyncio.to_thread(fp.read_bytes)
                form = _aiohttp.FormData()
                form.add_field("data", file_bytes, filename=fp.name)
                async with session.post(upload_url, data=form) as r:
                        if r.status != 200:
                            logger.warning(
                                "MAX: CDN upload failed for %s (status %d, type=%s)",
                                fp, r.status, media_type,
                            )
                            if media_type in ("audio", "video") and upload_token:
                                logger.info("MAX: audio/video CDN failed but we have token from /uploads, still trying")
                            else:
                                return None

                        # For audio/video: token already obtained from /uploads response
                        if upload_token:
                            return upload_token

                        # For file/image: parse CDN JSON response for token
                        try:
                            upload_data = await r.json()
                        except (json.JSONDecodeError, TypeError, ValueError):
                            logger.warning(
                                "MAX: CDN returned non-JSON for %s (type=%s)",
                                fp, media_type,
                            )
                            if media_type in ("audio", "video"):
                                return await self._upload(str(fp), "file")
                            return None
                        token = upload_data.get("token")
                        if not token and "photos" in upload_data:
                            photos = upload_data["photos"]
                            if isinstance(photos, dict):
                                first = next(iter(photos.values()), {})
                                token = first.get("token") if isinstance(first, dict) else None
                        if not token:
                            logger.warning(
                                "MAX: CDN response missing token for %s (type=%s)",
                                fp.name, media_type,
                            )
                            if media_type in ("audio", "video"):
                                return await self._upload(str(fp), "file")
                            return None
                        return token
        except Exception as e:  # noqa: BLE001 — adapter must not crash on transport/API errors
            logger.error("MAX: upload error: %s", e)
            return None
