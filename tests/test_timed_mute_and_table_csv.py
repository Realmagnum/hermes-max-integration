"""Tests for timed /mute and large-table CSV export (MTC-001..003)."""
from __future__ import annotations

import time
from unittest.mock import AsyncMock

import pytest
from gateway.platforms.base import SendResult
from max.mixins.base import parse_mute_duration
from max.mixins.table_renderer import TableRendererMixin


def _dm(text: str, mid: str = "m1") -> dict:
    return {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "chat_id": 100, "user_id": 42},
            "body": {"mid": mid, "text": text},
        },
    }


def test_mtc_001_parse_mute_duration_bounds():
    assert parse_mute_duration("30m") == 1800.0
    assert parse_mute_duration("2h") == 7200.0
    assert parse_mute_duration("1d") == 86400.0
    assert parse_mute_duration("15s") == 15.0
    assert parse_mute_duration("5s") is None  # too short
    assert parse_mute_duration("10d") is None  # >7d
    assert parse_mute_duration("abc") is None


@pytest.mark.asyncio
async def test_mtc_001_timed_mute_suppresses_and_auto_expires(make_adapter, tmp_path):
    a = make_adapter(extra={"allowed_users": ["42"]})
    a._muted_chats_path = tmp_path / "muted.json"
    a.send = AsyncMock(return_value=SendResult(success=True))

    # Enable timed mute for 30m
    assert await a._on_message_created(_dm("/mute 30m", mid="m1")) is None
    assert "user:42" in a._chat_muted_until
    assert "30m" in a.send.await_args.args[1]

    # Regular message suppressed while timer is active
    assert await a._on_message_created(_dm("hello during mute", mid="m2")) is None

    # Manual /unmute restores chat immediately
    assert await a._on_message_created(_dm("/unmute", mid="m3")) is None
    assert "user:42" not in a._chat_muted_until
    ev = await a._on_message_created(_dm("hello after unmute", mid="m4"))
    assert ev is not None and ev.text == "hello after unmute"

    # Expired timer auto-unmutes
    a._chat_muted_until["user:42"] = time.time() - 1.0
    ev2 = await a._on_message_created(_dm("after expiry", mid="m5"))
    assert ev2 is not None and ev2.text == "after expiry"
    assert "user:42" not in a._chat_muted_until


@pytest.mark.asyncio
async def test_mtc_001_timed_mute_persists_and_enforces_group_owner_guard(make_adapter, tmp_path):
    a = make_adapter(extra={"allowed_users": ["42", "99"], "group_policy": "open"})
    a._muted_chats_path = tmp_path / "muted.json"
    a._cross_session_users = {"42"}
    a.send = AsyncMock(return_value=SendResult(success=True))

    a._chat_muted_until["user:42"] = time.time() + 600.0
    a._chat_muted_until["user:expired"] = time.time() - 10.0
    a._save_muted_chats()
    loaded = a._load_muted_chats()
    assert "user:42" in loaded
    assert "user:expired" not in loaded

    group_mute = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 99, "name": "Bob"},
            "recipient": {"chat_type": "chat", "chat_id": 500},
            "body": {"mid": "gm1", "text": "/mute 30m"},
        },
    }
    assert await a._on_message_created(group_mute) is None
    assert "chat:500" not in a._chat_muted_until


def test_mtc_002_table_lines_to_csv_threshold_and_bom():
    lines = [
        "| Сервер | Статус |",
        "|---|---|",
        "| web-1 | OK |",
        "| web-2 | WARN |",
        "| db-1 | DOWN |",
    ]
    assert TableRendererMixin._table_lines_to_csv(lines, min_rows=0) is None
    assert TableRendererMixin._table_lines_to_csv(lines, min_rows=5) is None
    raw = TableRendererMixin._table_lines_to_csv(lines, min_rows=3)
    assert raw is not None
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    decoded = raw.decode("utf-8-sig")
    assert "Сервер,Статус" in decoded
    assert "db-1,DOWN" in decoded


@pytest.mark.asyncio
async def test_mtc_002_send_attaches_csv_for_large_table(make_adapter, max_api, tmp_path):
    a = make_adapter(extra={"table_csv_min_rows": 2})
    a._table_image_dir = tmp_path / "tables"
    a.send_document = AsyncMock(return_value=SendResult(success=True))

    md = (
        "| Key | Value |\n"
        "|---|---|\n"
        "| alpha | 1 |\n"
        "| beta | 2 |\n"
    )
    res = await a.send("user:42", md)
    assert res.success is True
    a.send_document.assert_awaited_once()
    assert a.send_document.await_args.kwargs["caption"] == "📊 table-1.csv"
