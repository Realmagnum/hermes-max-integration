"""Tests for persistent polling marker and quiet hours (SQH-001..003)."""
from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import pytest
from gateway.config import PlatformConfig
from max.mixins import standalone
from max.mixins.base import is_quiet_now, parse_quiet_hours


def test_sqh_001_poll_marker_persist_restore_and_stale_fallback(make_adapter, tmp_path):
    a = make_adapter()
    a._poll_state_path = tmp_path / "max_poll_state.json"
    assert a._load_poll_marker() == 0

    a._save_poll_marker(987654321)
    assert a._load_poll_marker() == 987654321

    # Stale (>24h) marker is ignored
    stale = {"marker": 987654321, "saved_at": time.time() - 90000}
    a._poll_state_path.write_text(json.dumps(stale), encoding="utf-8")
    assert a._load_poll_marker() == 0

    # Corrupt JSON falls back safely to 0
    a._poll_state_path.write_text("{not-json", encoding="utf-8")
    assert a._load_poll_marker() == 0


def test_sqh_002_quiet_hours_parsing_and_overnight_window():
    overnight = parse_quiet_hours("23:00-08:00")
    assert overnight == (23 * 60, 8 * 60)
    assert is_quiet_now(overnight, datetime(2026, 12, 13, 23, 30, tzinfo=UTC)) is True
    assert is_quiet_now(overnight, datetime(2026, 12, 13, 3, 15, tzinfo=UTC)) is True
    assert is_quiet_now(overnight, datetime(2026, 12, 13, 8, 0, tzinfo=UTC)) is False
    assert is_quiet_now(overnight, datetime(2026, 12, 13, 14, 0, tzinfo=UTC)) is False

    daytime = parse_quiet_hours("13:00-14:30")
    assert is_quiet_now(daytime, datetime(2026, 12, 13, 13, 45, tzinfo=UTC)) is True
    assert is_quiet_now(daytime, datetime(2026, 12, 13, 15, 0, tzinfo=UTC)) is False

    assert parse_quiet_hours("") is None
    assert parse_quiet_hours("invalid") is None
    assert parse_quiet_hours("25:00-08:00") is None
    assert parse_quiet_hours("08:00-08:00") is None


@pytest.mark.asyncio
async def test_sqh_002_adapter_and_standalone_send_respect_quiet_hours(make_adapter, max_api, monkeypatch):
    a = make_adapter(extra={"quiet_hours": "23:00-08:00"})
    monkeypatch.setattr(a, "_is_quiet_hours", lambda now=None: True)
    res = await a.send("user:42", "Night cron summary")
    assert res.success is True
    assert max_api.json_body(max_api.calls("POST", "/messages")[-1])["notify"] is False

    monkeypatch.setattr(standalone, "_standalone_get_token", lambda _: "dummy-token")
    monkeypatch.setattr(standalone.httpx, "AsyncClient", lambda **_: max_api.client())
    monkeypatch.setattr(standalone, "is_quiet_now", lambda window, now=None: True)
    sres = await standalone._standalone_send(
        PlatformConfig(enabled=True, extra={"quiet_hours": "23:00-08:00"}), "user:42", "Quiet cron",
    )
    assert sres["success"] is True
    assert max_api.json_body(max_api.calls("POST", "/messages")[-1])["notify"] is False


@pytest.mark.asyncio
async def test_sqh_002_quiet_hours_and_link_preview_on_interactive_and_media(make_adapter, max_api):
    a = make_adapter(extra={"quiet_hours": "00:00-23:59", "disable_link_preview": True})
    res1 = await a._post_interactive("user:42", "hi", [[{"type": "callback", "text": "ok", "payload": "x"}]])
    assert res1.success is True
    assert max_api.json_body(max_api.calls("POST", "/messages")[-1])["notify"] is False
    assert max_api.calls("POST", "/messages")[-1].url.params.get("disable_link_preview") == "true"

    res2 = await a.send_image("user:42", "https://example.com/a.png", caption="img")
    assert res2.success is True
    assert max_api.json_body(max_api.calls("POST", "/messages")[-1])["notify"] is False

    res3 = await a._send_attachment_body("user:42", {"text": "doc", "attachments": []})
    assert res3.success is True
    assert max_api.json_body(max_api.calls("POST", "/messages")[-1])["notify"] is False
