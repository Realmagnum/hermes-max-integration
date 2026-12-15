from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from gateway.platforms.base import BasePlatformAdapter, MessageEvent

_QUIET_HOURS_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})\s*$")
_MUTE_DURATION_RE = re.compile(r"^\s*(\d+)\s*([smhdSMHD])\s*$")
_MUTE_UNIT_SECONDS = {"s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


def parse_mute_duration(raw: str | None) -> float | None:
    """Parse timed mute duration ``<N>s|m|h|d`` (10 seconds .. 7 days)."""
    text = str(raw or "").strip()
    if not text:
        return None
    m = _MUTE_DURATION_RE.match(text)
    if not m:
        return None
    seconds = int(m.group(1)) * _MUTE_UNIT_SECONDS[m.group(2).lower()]
    if not (10.0 <= seconds <= 7 * 86400.0):
        return None
    return seconds


def parse_quiet_hours(raw: str | None) -> tuple[int, int] | None:
    """Parse ``HH:MM-HH:MM`` into ``(start_minute, end_minute)`` in ``0..1439``."""
    text = str(raw or "").strip()
    if not text:
        return None
    m = _QUIET_HOURS_RE.match(text)
    if not m:
        return None
    sh, sm, eh, em = (int(g) for g in m.groups())
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        return None
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min == end_min:
        return None
    return (start_min, end_min)


def is_quiet_now(window: tuple[int, int] | None, now: datetime | None = None) -> bool:
    """Return True if *now* (local time by default) falls inside *window*."""
    if not window:
        return False
    start_min, end_min = window
    dt = now if now is not None else datetime.now(tz=UTC).astimezone()
    current = dt.hour * 60 + dt.minute
    if start_min < end_min:
        return start_min <= current < end_min
    return current >= start_min or current < end_min


class MaxApiResponseError(RuntimeError):
    """Raised when MAX API returns HTTP 200 with JSON body ``{"success": false}``."""

    def __init__(self, code: str = "", message: str = ""):
        self.code = str(code or "")
        self.api_message = str(message or "")
        detail = ": ".join(part for part in (self.code, self.api_message) if part) or "success=false"
        super().__init__(f"MAX API error ({detail})")


def check_max_json_response(data: Any) -> dict[str, Any]:
    """Validate MAX API JSON payload; raise MaxApiResponseError on ``success: false``."""
    if isinstance(data, dict):
        if data.get("success") is False:
            raise MaxApiResponseError(
                code=str(data.get("code") or ""),
                message=str(data.get("message") or data.get("error") or ""),
            )
        return data
    return {}


def truncate_filename(name: str, max_len: int = 200) -> str:
    """Truncate a filename to ``<= max_len`` characters while preserving its extension."""
    clean = str(name or "").strip()
    if not clean or len(clean) <= max_len:
        return clean
    p = Path(clean)
    suffix = p.suffix
    if suffix and len(suffix) < max_len:
        stem_budget = max_len - len(suffix)
        return f"{p.stem[:stem_budget]}{suffix}"
    return clean[:max_len]


def safe_url_for_log(url: object, *, max_path: int = 200) -> str:
    """Return ``scheme://host[:port]/path`` with no userinfo, query or fragment.

    This is the single logging sanitizer for outbound/inbound URLs. Malformed or
    non-HTTP(S) values collapse to ``[invalid-url]`` so control characters or
    credentials cannot reach a log message through a parse error.
    """
    try:
        parsed = urlsplit(str(url or ""))
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        port = parsed.port
    except (TypeError, ValueError):
        return "[invalid-url]"
    if scheme not in {"http", "https"} or not hostname:
        return "[invalid-url]"
    host = hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    authority = f"{host}:{port}" if port else host
    path = parsed.path or "/"
    path = "".join(ch for ch in path if ch.isprintable())[:max_path] or "/"
    return f"{scheme}://{authority}{path}"

logger = logging.getLogger(__name__)


def _is_retryable_http_status(status: int) -> bool:
    """Classify a MAX API HTTP status for the gateway reconnect loop.

    429 (rate limited) and 5xx (server side) are transient — reconnecting may
    succeed. Every other non-200 status (401/403/404/...) signals a token,
    access or configuration problem that a blind retry will not fix.
    """
    return status == 429 or status >= 500


def _http_body_snippet(resp: Any, limit: int = 200) -> str:
    """Best-effort ``": <body excerpt>"`` for error messages. Never raises."""
    try:
        text = " ".join((resp.text or "").split())
    except Exception:  # noqa: BLE001 — error reporting must never raise
        return ""
    return f": {text[:limit]}" if text else ""


def _message_recipient_params(target: str) -> dict[str, str]:
    """Resolve message recipients; explicit namespaces take precedence over sign."""
    parts = target.split(":", 1)
    if len(parts) > 1:
        namespace, target_id = parts
        return {"chat_id" if namespace == "chat" else "user_id": target_id}
    try:
        is_chat = int(target) < 0
    except (ValueError, TypeError):
        is_chat = False
    return {"chat_id" if is_chat else "user_id": target}


class MaxBaseMixin(BasePlatformAdapter):
    """
    Base mixin for MAX Platform Adapter.
    Holds core state and shared properties.
    """

    _http_client: httpx.AsyncClient | None
    _media_ready_attempts: int
    _media_ready_timeout: float
    _token: str
    _message_queue: asyncio.Queue[MessageEvent]
    _running: bool
    _stop: asyncio.Event
    _background_tasks: set[asyncio.Task]
    _dm_user_ids: dict[str, str]
    _dm_chat_ids: dict[str, str]
    # Outbound transport recovery (implemented on MaxAdapter; declared here
    # so mixins can rotate the client after a connection-level failure).
    _client_broken: bool
    def _note_transport_failure(self, exc: BaseException, client: httpx.AsyncClient | None = None) -> None: ...
    async def _ensure_http_client(self) -> httpx.AsyncClient: ...

    def _resolve_recipient_params(self, target: str) -> dict[str, str]:
        """Resolve message recipient query params with bare-negative and DM mapping."""
        params = _message_recipient_params(target)
        if ":" not in target and "user_id" in params:
            dm_user_ids = getattr(self, "_dm_user_ids", None) or {}
            params["user_id"] = dm_user_ids.get(target, params["user_id"])
        return params

    def _apply_link_preview_param(self, params: dict[str, str], *, force: bool = False) -> dict[str, str]:
        """Attach ``disable_link_preview=true`` when configured or explicitly forced."""
        if force or getattr(self, "_disable_link_preview", False):
            return {**params, "disable_link_preview": "true"}
        return params

    def _is_quiet_hours(self, now: datetime | None = None) -> bool:
        """Return True when quiet hours are active and push notifications should be muted."""
        return is_quiet_now(getattr(self, "_quiet_hours_window", None), now=now)

    def _remember_dm(self, chat_id: str | int | None, user_id: str | int | None) -> None:
        """Record bidirectional mapping between MAX DM chat_id and user_id.

        Hermes Core addresses DMs via scoped 'user:<user_id>' for user-level session
        isolation, but the MAX Bot API strictly requires the integer chat_id for
        chat endpoints such as POST /chats/{chat_id}/actions and GET /chats/{chat_id}.
        """
        if not chat_id or not user_id:
            return
        cid = str(chat_id).strip()
        uid = str(user_id).strip()
        if not cid or not uid:
            return
        if not hasattr(self, "_dm_user_ids") or self._dm_user_ids is None:
            self._dm_user_ids = {}
        if not hasattr(self, "_dm_chat_ids") or self._dm_chat_ids is None:
            self._dm_chat_ids = {}
        self._dm_user_ids[cid] = uid
        self._dm_user_ids[f"chat:{cid}"] = uid
        self._dm_chat_ids[uid] = cid
        self._dm_chat_ids[f"user:{uid}"] = cid

    def _resolve_chat_id(self, chat_id: str) -> str:
        """Resolve a scoped chat_id (e.g. 'user:123' or 'chat:456') to a MAX chat_id.

        For DMs where chat_id is 'user:<uid>' or '<uid>', looks up the actual
        MAX dialog chat_id in _dm_chat_ids. If known, returns that chat_id.
        Otherwise falls back to the raw target ID.
        """
        if not chat_id:
            return ""
        dm_chat_ids = getattr(self, "_dm_chat_ids", None)
        if dm_chat_ids:
            if chat_id in dm_chat_ids:
                return dm_chat_ids[chat_id]
            parts = chat_id.split(":", 1)
            raw_id = parts[1] if len(parts) > 1 else chat_id
            if raw_id in dm_chat_ids:
                return dm_chat_ids[raw_id]
            return raw_id
        parts = chat_id.split(":", 1)
        return parts[1] if len(parts) > 1 else chat_id
