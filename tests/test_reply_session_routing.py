"""Tests for reply-to-session LRU index and quick-switch button (RPLY-001..003)."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from gateway.platforms.base import SendResult
from max.mixins.reply_routing import ReplySessionIndex


def test_rply_001_lru_index_persists_and_evicts(tmp_path):
    idx_path = tmp_path / "reply_sessions.json"
    idx = ReplySessionIndex(idx_path, max_entries=3)
    idx.record("m1", "sess-a", "user:42")
    idx.record("m2", "sess-b", "user:42")
    idx.record("m3", "sess-c", "user:42")
    assert len(idx) == 3
    # Touch m1 so m2 becomes oldest
    assert idx.lookup("m1")["session_id"] == "sess-a"
    idx.record("m4", "sess-d", "user:42")
    assert len(idx) == 3
    assert idx.lookup("m2") is None
    assert idx.lookup("m1")["session_id"] == "sess-a"

    # Persists across reload
    reloaded = ReplySessionIndex(idx_path, max_entries=3)
    assert reloaded.lookup("m4")["session_id"] == "sess-d"


@pytest.mark.asyncio
async def test_rply_002_cross_session_reply_offers_owner_bound_switch_button(make_adapter, max_api, tmp_path):
    a = make_adapter(extra={
        "allowed_users": ["42", "99"],
        "cross_session": True,
        "cross_session_users": ["42"],
    })
    a._reply_sessions = ReplySessionIndex(tmp_path / "reply.json")
    a._post_interactive = AsyncMock(return_value=SendResult(success=True, message_id="mid-hint"))
    a.delete_message = AsyncMock(return_value=SendResult(success=True))

    # Outbound message from sess-old recorded via send()
    max_api.route("POST", "/messages", json_body={"message": {"body": {"mid": "mid-old-bot"}}})
    res = await a.send("user:42", "Old reply", metadata={"session_id": "sess-old-123456"})
    assert res.success
    assert a._reply_sessions.lookup("mid-old-bot")["session_id"] == "sess-old-123456"

    # Active session is now sess-current
    a._active_chat_session["user:42"] = "sess-current-999"

    # Same-session reply does NOT post a hint button
    a._reply_sessions.record("mid-cur-bot", "sess-current-999", "user:42")
    await a._on_message_created({
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "chat_id": 100, "user_id": 42},
            "body": {"mid": "m-same", "text": "follow up"},
            "link": {"type": "reply", "mid": "mid-cur-bot"},
        },
    })
    a._post_interactive.assert_not_awaited()

    # Cross-session reply DOES post a hint button without dropping the user turn
    ev = await a._on_message_created({
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "chat_id": 100, "user_id": 42},
            "body": {"mid": "m-cross", "text": "back to old"},
            "link": {"type": "reply", "mid": "mid-old-bot"},
        },
    })
    assert ev is not None and ev.text == "back to old"
    a._post_interactive.assert_awaited_once()
    kb = a._post_interactive.await_args.args[2]
    payload = kb[0][0]["payload"]
    assert payload.startswith("rply:") and payload.endswith(":switch")

    # Foreign user tap is refused
    assert await a._handle_reply_switch_callback(payload, "99", "user:42", "mid-hint") is None

    # Owner tap switches session via /resume --all <target_sid>
    switch_ev = await a._handle_reply_switch_callback(payload, "42", "user:42", "mid-hint")
    assert switch_ev is not None
    assert switch_ev.text == "/resume --all sess-old-123456"
    assert a._active_chat_session["user:42"] == "sess-old-123456"


@pytest.mark.asyncio
async def test_rply_002_async_index_defers_write_until_flush(make_adapter, tmp_path):
    idx_path = tmp_path / "reply_idx.json"
    a = make_adapter()
    a._reply_sessions = ReplySessionIndex(idx_path)
    a._reply_sessions.record("mid-async-1", "sess-async-1", "user:42")
    assert not idx_path.exists()
    await a.disconnect()
    assert idx_path.is_file()
    reloaded = ReplySessionIndex(idx_path)
    assert reloaded.lookup("mid-async-1")["session_id"] == "sess-async-1"
