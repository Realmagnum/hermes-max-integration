"""Regression coverage for the 2026-12-15 audit remediation contracts."""
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from gateway.config import PlatformConfig
from max.mixins import media_upload, standalone
from max.mixins.base import safe_url_for_log

import adapter

# ── AUD-006: URL sanitizer and raw-payload logging ───────────────────────


def test_safe_url_for_log_strips_credentials_query_fragment_and_controls():
    raw = "https://user:pass@cdn.max.ru:8443/private/voice.ogg?signature=SECRET&expires=1#frag\r\n"
    cleaned = safe_url_for_log(raw)
    assert cleaned == "https://cdn.max.ru:8443/private/voice.ogg"
    assert "SECRET" not in cleaned and "pass" not in cleaned and "\r" not in cleaned
    assert safe_url_for_log("not a url") == "[invalid-url]"
    assert safe_url_for_log("https://[::1]:bad/") == "[invalid-url]"
    assert adapter.MaxAdapter._safe_url_for_log(raw) == cleaned
    assert media_upload._safe_url_for_log(raw) == cleaned


@pytest.mark.asyncio
async def test_inbound_without_text_or_media_does_not_log_raw_payload(make_adapter, caplog):
    import logging

    a = make_adapter(extra={"allowed_users": ["42"]})
    caplog.set_level(logging.WARNING)
    update = {
        "update_type": "message_created",
        "secret_root_field": "PRIVATE-CONTACT-DATA",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "user_id": 42},
            "body": {"mid": "m-empty", "text": ""},
        },
    }
    await a._on_message_created(update)
    assert "PRIVATE-CONTACT-DATA" not in caplog.text
    assert "no text or downloadable media" in caplog.text


# ── AUD-004: batch images must not replay ambiguous POST outcomes ────────


@pytest.mark.asyncio
async def test_batch_ambiguous_timeout_does_not_fallback(make_adapter, max_api, monkeypatch, tmp_path):
    paths = [tmp_path / "one.png", tmp_path / "two.png"]
    for path in paths:
        path.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    max_api.route("POST", "/uploads", json_body={"url": "https://upload.max.ru/u", "token": "t"})
    max_api.fail("POST", "/messages", httpx.ReadTimeout("batch timeout"))
    monkeypatch.setattr(media_upload, "post_file", AsyncMock(return_value=(200, {"token": "t"})))
    a = make_adapter()
    a.send_action = AsyncMock()

    result = await a.send_multiple_images("user:42", [(str(p), "cap") for p in paths])

    assert result.success is False and result.retryable is False
    assert len(max_api.calls("POST", "/uploads")) == 2
    assert len(max_api.calls("POST", "/messages")) == 1


@pytest.mark.asyncio
async def test_batch_invalid_json_200_does_not_fallback(monkeypatch, tmp_path):
    paths = [tmp_path / "one.png", tmp_path / "two.png"]
    for path in paths:
        path.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    calls = {"post": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/uploads":
            return httpx.Response(200, json={"url": "https://upload.max.ru/u", "token": "t"})
        calls["post"] += 1
        return httpx.Response(200, content=b"not json")

    monkeypatch.setattr(media_upload, "post_file", AsyncMock(return_value=(200, {"token": "t"})))
    a = adapter.MaxAdapter(PlatformConfig(enabled=True, token="test-token", extra={"token": "test-token"}))
    a._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://platform-api2.max.ru")
    a._running = True
    a.send_action = AsyncMock()
    try:
        result = await a.send_multiple_images("user:42", [(str(p), "cap") for p in paths])
    finally:
        await a._http_client.aclose()
    assert result.success is False
    assert calls["post"] == 1


# ── AUD-007: limiter coverage and transport recovery ─────────────────────


@pytest.mark.asyncio
async def test_standalone_send_uses_rate_limiter(max_api, monkeypatch):
    calls = []

    class Limiter:
        async def acquire(self, chat_id, *, priority="normal"):
            calls.append((chat_id, priority))
            return 0.0

    monkeypatch.setattr(standalone, "_standalone_rate_limiter", lambda _cfg: Limiter())
    monkeypatch.setattr(standalone, "_standalone_get_token", lambda _: "dummy-token")
    monkeypatch.setattr(standalone.httpx, "AsyncClient", lambda **_: max_api.client())
    result = await standalone._standalone_send(PlatformConfig(enabled=True), "user:42", "hello")
    assert result["success"] is True
    assert calls == [("user:42", "normal")]


@pytest.mark.asyncio
async def test_delete_and_remote_image_mark_transport_failure_and_ensure_client():
    a = adapter.MaxAdapter(PlatformConfig(enabled=True, token="t", extra={"token": "t"}))
    a._running = True
    a.send_action = AsyncMock()
    errors = {"delete": 0, "post": 0}

    class Client:
        async def delete(self, *args, **kwargs):
            errors["delete"] += 1
            raise httpx.ConnectError("reset")

        async def post(self, *args, **kwargs):
            errors["post"] += 1
            raise httpx.ConnectTimeout("timeout")

    client = Client()
    a._http_client = client
    assert (await a.delete_message("user:42", "mid-1")).success is False
    assert a._client_broken is True
    a._client_broken = False
    assert (await a.send_image("user:42", "https://cdn.max.ru/a.png")).success is False
    assert a._client_broken is True
    assert errors == {"delete": 1, "post": 1}


# ── AUD-008: polling marker acknowledgement ──────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("handler_fails", [False, True])
async def test_poll_marker_saved_only_after_event_dispatch(max_api, make_adapter, tmp_path, handler_fails):
    import adapter as adapter_mod

    async def no_sleep(_delay):
        return None

    a = make_adapter(extra={"allowed_users": ["42"]})
    a._poll_state_path = tmp_path / "poll.json"
    a._stop.clear()
    calls = {"n": 0}

    def updates(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return 200, {
                "updates": [{
                    "update_type": "message_created",
                    "message": {
                        "sender": {"user_id": 42, "name": "Alice"},
                        "recipient": {"chat_type": "dialog", "user_id": 42},
                        "body": {"mid": "poll-mid-1", "text": "hello"},
                    },
                }],
                "marker": 4242,
            }
        a._stop.set()
        return 200, {"updates": [], "marker": 0}

    max_api.route("GET", "/updates", 200, updates)
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(adapter_mod, "_poll_sleep", no_sleep)
    try:
        await asyncio.wait_for(a._poll_loop(), timeout=3)
        # Event is still queued (not dispatched): marker must not be durable.
        assert a._load_poll_marker() == 0
        if handler_fails:
            a.handle_message = AsyncMock(side_effect=RuntimeError("handler boom"))
        else:
            a.handle_message = AsyncMock()
        a._running = True
        consumer = asyncio.create_task(a._queue_poll_loop())
        try:
            for _ in range(100):
                if a.handle_message.await_count >= 1:
                    break
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
            assert a.handle_message.await_count == 1
            expected = 0 if handler_fails else 4242
            assert a._load_poll_marker() == expected
        finally:
            a._running = False
            consumer.cancel()
            await consumer
    finally:
        monkeypatch.undo()


# ── AUD-009: standalone audio normalization and cleanup ──────────────────


@pytest.mark.asyncio
async def test_standalone_audio_normalizes_in_private_temp_dir(max_api, monkeypatch, tmp_path):
    import aiohttp

    source = tmp_path / "speech.wav"
    source.write_bytes(b"RIFF0000WAVE")
    sibling = source.with_suffix(".ogg")
    sibling.write_bytes(b"KEEP")
    normalized_dirs = []
    uploaded = []

    def normalize(path, *, output_dir):
        normalized_dirs.append(Path(output_dir))
        assert Path(output_dir) != source.parent
        artifact = Path(output_dir) / "normalized.ogg"
        artifact.write_bytes(b"OggSconverted")
        return str(artifact)

    async def fake_post_file(session, url, path, kind, *, admitted=None):
        uploaded.append((path, kind, Path(path).exists()))
        return 200, {"token": "audio-token"}

    monkeypatch.setattr(standalone, "normalize_audio_for_max", normalize)
    monkeypatch.setattr(standalone, "post_file", fake_post_file)
    monkeypatch.setattr(standalone, "_standalone_get_token", lambda _: "dummy-token")
    monkeypatch.setattr(standalone.httpx, "AsyncClient", lambda **_: max_api.client())
    monkeypatch.setattr(aiohttp, "TCPConnector", lambda **kw: MagicMock())

    class DummySession:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(aiohttp, "ClientSession", DummySession)
    max_api.route("POST", "/uploads", json_body={"url": "https://upload.max.ru/u", "token": "audio-token"})
    max_api.route("POST", "/messages", json_body={"message": {"body": {"mid": "m-audio"}}})

    result = await standalone._standalone_send(
        PlatformConfig(enabled=True, extra={"rate_per_chat": 100.0, "rate_global": 100.0}),
        "user:42", "", media_files=[(str(source), False)],
    )

    assert result["success"] and result["media_sent"] == 1
    assert normalized_dirs and not normalized_dirs[0].exists()
    assert uploaded == [(str(normalized_dirs[0] / "normalized.ogg"), "audio", True)]
    assert sibling.read_bytes() == b"KEEP"
    assert source.read_bytes() == b"RIFF0000WAVE"


# ── AUD-005: adapter audio path keeps sibling and cleans artifact ────────


@pytest.mark.asyncio
async def test_adapter_audio_uses_private_temp_dir_and_cleans_after_failure(
    make_adapter, max_api, monkeypatch, tmp_path,
):
    source = tmp_path / "speech.wav"
    source.write_bytes(b"RIFF0000WAVE")
    sibling = source.with_suffix(".ogg")
    sibling.write_bytes(b"KEEP")
    seen = {}

    def transcode(src, dst):
        seen["path"] = Path(dst)
        Path(dst).write_bytes(b"OggSconverted")
        return True

    monkeypatch.setattr(media_upload, "_transcode_to_opus_ogg", transcode)
    max_api.route("POST", "/uploads", json_body={"url": "https://upload.max.ru/u", "token": "audio-token"})
    max_api.fail("POST", "/messages", httpx.ReadTimeout("send timeout"))
    a = make_adapter()
    a._media_ready_attempts = 1
    a.send_action = AsyncMock()

    result = await a.send_voice("user:42", str(source))

    assert result.success is False
    assert sibling.read_bytes() == b"KEEP"
    assert seen["path"].parent != source.parent
    assert not seen["path"].exists()
    assert not seen["path"].parent.exists()


# ── AUD-003: packaging declarations ─────────────────────────────────────


def test_pyproject_packages_directory_plugin_with_resources_and_entrypoint():
    import tomllib

    root = Path(__file__).resolve().parents[1]
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    setuptools_cfg = data["tool"]["setuptools"]
    assert setuptools_cfg["package-dir"] == {
        "hermes_max_integration": ".",
        "hermes_max_integration.mixins": "mixins",
    }
    assert set(setuptools_cfg["packages"]) == {
        "hermes_max_integration", "hermes_max_integration.mixins",
    }
    assert data["project"]["entry-points"]["hermes_agent.plugins"] == {
        "max-platform": "hermes_max_integration:register",
    }
    resources = setuptools_cfg["package-data"]["hermes_max_integration"]
    for needed in ("plugin.yaml", "assets/certs/*", "locales/*", "skills/**/*", "desktop/plugin.js"):
        assert needed in resources
    for root_file in (
        "__init__.py", "adapter.py", "attachment_tool.py", "host_bridge.py",
        "tools.py", "ssl_support.py", "credential_support.py", "media_caption.py",
    ):
        assert (root / root_file).is_file()


# ── AUD-010: invalid-secret requests do not consume delivery slots ───────


@pytest.mark.asyncio
async def test_webhook_invalid_secret_flood_does_not_rate_limit_valid_sender():
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from max.mixins.webhook import WEBHOOK_SECRET_HEADER

    a = adapter.MaxAdapter(PlatformConfig(
        enabled=True, token="tok",
        extra={"token": "tok", "host": "127.0.0.1", "path": "/max/webhook", "webhook_secret": "s3cret"},
    ))
    a._build_event = AsyncMock(return_value=None)
    client = TestClient(TestServer(a._build_webhook_app(web)))
    await client.start_server()
    try:
        for _ in range(35):
            resp = await client.post("/max/webhook", data=b"{}", headers={WEBHOOK_SECRET_HEADER: "wrong"})
            assert resp.status == 403
        ok = await client.post("/max/webhook", data=b"{}", headers={WEBHOOK_SECRET_HEADER: "s3cret"})
        assert ok.status == 200
    finally:
        await client.close()


def test_poll_marker_recovers_after_failed_batch_max_skip(make_adapter, tmp_path):
    import time

    a = make_adapter()
    a._poll_state_path = tmp_path / "poll.json"
    a._POLL_FAILED_BATCH_MAX_SKIP = 3
    a._poll_ack_batches = [
        {"marker": 100, "remaining": 0, "failed": True, "failed_at": time.monotonic()},
        {"marker": 101, "remaining": 0, "failed": False},
        {"marker": 102, "remaining": 0, "failed": False},
    ]
    a._confirm_poll_batches()
    assert a._load_poll_marker() == 0

    a._poll_ack_batches.append({"marker": 103, "remaining": 0, "failed": False})
    a._confirm_poll_batches()
    assert a._load_poll_marker() == 103


@pytest.mark.asyncio
async def test_answer_callback_uses_critical_priority_and_clears_attachments(make_adapter, max_api):
    a = make_adapter()
    a._rate_limiter.acquire = AsyncMock()
    max_api.route("POST", "/answers", 200, {"success": True})
    res = await a._answer_callback(
        {"callback": {"callback_id": "cb-1"}},
        chat_id="user:42",
        text="Approved",
    )
    assert res.success is True
    a._rate_limiter.acquire.assert_awaited_once_with("user:42", priority="critical")
    sent_body = max_api.json_body(max_api.calls("POST", "/answers")[-1])
    assert sent_body["message"]["attachments"] == []
