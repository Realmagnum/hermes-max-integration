"""Final HTTP transport boundary for the isolated MAX deployment test stand (MTS-002).

Activated ONLY when ``HERMES_MAX_STAND_URL`` is set in the environment and this
directory is placed on ``PYTHONPATH``. Production plugin code (including
``MAX_API_BASE``, ``_ALLOWED_UPLOAD_HOSTS``, DNS/SSRF checks, and ``Authorization``
handling) runs completely unmodified.

Guarantees:
- Only loopback ``HERMES_MAX_STAND_URL`` targets are accepted (fail-closed).
- Official MAX API hosts are routed to ``HERMES_MAX_STAND_URL``.
- Official MAX CDN upload hosts are routed to ``HERMES_MAX_STAND_URL/cdn-upload``.
- Loopback hosts (fake LLM provider, local webhook) pass through directly.
- All other outbound HTTP hosts are blocked fail-closed and logged.
"""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

MAX_API_HOSTS = frozenset({
    "platform-api2.max.ru",
    "platform-api.max.ru",
    "botapi.max.ru",
})

MAX_CDN_HOSTS = frozenset({
    "platform-api2.max.ru",
    "platform-api.max.ru",
    "cdn.max.ru",
    "storage.max.ru",
    "upload.max.ru",
    "iu.oneme.ru",
    "fu.oneme.ru",
})

MAX_CDN_SUFFIXES = (".max.ru", ".oneme.ru", ".okcdn.ru")


def is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    clean = host.strip().lower().strip("[]")
    if clean == "localhost":
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


def validate_stand_url(raw: str) -> str:
    parsed = urlsplit(str(raw or "").strip())
    if parsed.scheme != "http" or not is_loopback_host(parsed.hostname) or not parsed.port:
        raise RuntimeError(
            f"HERMES_MAX_STAND_URL must be an http:// loopback URL with an explicit port, got {raw!r}"
        )
    if parsed.username or parsed.password:
        raise RuntimeError("HERMES_MAX_STAND_URL must not contain userinfo")
    host = parsed.hostname or ""
    netloc = f"[{host}]:{parsed.port}" if ":" in host else f"{host}:{parsed.port}"
    return f"http://{netloc}"


def is_allowed_cdn_host(host: str | None) -> bool:
    if not host:
        return False
    clean = host.strip().lower()
    return clean in MAX_CDN_HOSTS or clean.endswith(MAX_CDN_SUFFIXES)


def _record_event(log_path: str | None, payload: dict[str, Any]) -> None:
    if not log_path:
        return
    try:
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass


def install_transport_boundary(stand_url: str | None = None, egress_log: str | None = None) -> bool:
    """Install loopback-only routing hooks on httpx and aiohttp. Returns True if installed."""
    raw_url = os.environ.get("HERMES_MAX_STAND_URL", "") if stand_url is None else stand_url
    if not raw_url:
        return False
    base = validate_stand_url(raw_url)
    log_path = os.environ.get("HERMES_MAX_STAND_EGRESS_LOG") if egress_log is None else egress_log

    import httpx

    if not getattr(httpx.AsyncClient.send, "_hermes_max_stand_wrapped", False):
        orig_httpx_send = httpx.AsyncClient.send

        async def _stand_httpx_send(self: Any, request: httpx.Request, *args: Any, **kwargs: Any) -> Any:
            host = (request.url.host or "").lower()
            if host in MAX_API_HOSTS:
                raw_path = request.url.raw_path.decode("ascii")
                request.url = httpx.URL(base + raw_path)
                _record_event(log_path, {"client": "httpx", "action": "rewrite_api", "method": request.method, "path": request.url.path})
                return await orig_httpx_send(self, request, *args, **kwargs)
            if is_loopback_host(host):
                return await orig_httpx_send(self, request, *args, **kwargs)
            _record_event(log_path, {"client": "httpx", "action": "blocked", "method": request.method, "host": host})
            raise httpx.ConnectError(f"Blocked outbound request in MAX test stand: {host}", request=request)

        _stand_httpx_send._hermes_max_stand_wrapped = True  # type: ignore[attr-defined]
        httpx.AsyncClient.send = _stand_httpx_send  # type: ignore[method-assign]

    try:
        import aiohttp
    except ImportError:
        aiohttp = None  # type: ignore[assignment]

    if aiohttp is not None and not getattr(aiohttp.ClientSession._request, "_hermes_max_stand_wrapped", False):
        orig_aio_request = aiohttp.ClientSession._request
        base_parsed = urlsplit(base)

        async def _stand_aio_request(self: Any, method: str, str_or_url: Any, *args: Any, **kwargs: Any) -> Any:
            parsed = urlsplit(str(str_or_url))
            host = (parsed.hostname or "").lower()
            if is_loopback_host(host):
                return await orig_aio_request(self, method, str_or_url, *args, **kwargs)
            if host in MAX_API_HOSTS or is_allowed_cdn_host(host):
                new_path = "/cdn-upload" + (parsed.path or "/")
                rewritten = urlunsplit(("http", base_parsed.netloc, new_path, parsed.query, ""))
                # Plain HTTP loopback cannot use an https SSLContext passed by production code.
                kwargs["ssl"] = False
                _record_event(log_path, {"client": "aiohttp", "action": "rewrite_cdn", "method": method, "path": parsed.path})
                return await orig_aio_request(self, method, rewritten, *args, **kwargs)
            _record_event(log_path, {"client": "aiohttp", "action": "blocked", "method": method, "host": host})
            raise aiohttp.ClientConnectionError(f"Blocked outbound request in MAX test stand: {host}")

        _stand_aio_request._hermes_max_stand_wrapped = True  # type: ignore[attr-defined]
        aiohttp.ClientSession._request = _stand_aio_request  # type: ignore[method-assign]

    return True


install_transport_boundary()
