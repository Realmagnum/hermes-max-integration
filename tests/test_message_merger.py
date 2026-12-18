"""Unit tests for optional inbound message & album merger (MRG-001–005)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from gateway.config import PlatformConfig
from gateway.platforms.base import MessageEvent, MessageType

import adapter


def _make_adapter(extra: dict | None = None):
    cfg = PlatformConfig(
        enabled=True,
        token="test-token",
        extra={"token": "test-token", "allowed_users": ["42", "99"], "group_policy": "open", **(extra or {})},
    )
    return adapter.MaxAdapter(cfg)


def _event(
    a,
    text: str = "",
    *,
    chat_id: str = "user:42",
    user_id: str = "42",
    mid: str = "m1",
    media_urls: list[str] | None = None,
    media_types: list[str] | None = None,
    raw_message: dict | None = None,
) -> MessageEvent:
    chat_type = "dm" if chat_id.startswith("user:") else "group"
    source = a.build_source(
        chat_id=chat_id,
        chat_name=chat_id,
        chat_type=chat_type,
        user_id=user_id,
        user_name=f"User {user_id}",
    )
    urls = media_urls or []
    types = media_types or []
    msg_type = a._derive_message_type(text, types)
    return MessageEvent(
        text=text,
        message_type=msg_type,
        source=source,
        raw_message=raw_message or {"message": {"body": {"mid": mid, "text": text}}},
        message_id=mid,
        media_urls=urls,
        media_types=types,
    )


class TestMessageMergerConfig:
    """MRG-001: opt-in configuration, clamping, and YAML/env precedence."""

    def test_defaults_and_clamping(self, monkeypatch):
        assert _make_adapter()._message_merge_ms == 0
        assert _make_adapter({"message_merge_ms": -50})._message_merge_ms == 0
        assert _make_adapter({"message_merge_ms": "not-an-int"})._message_merge_ms == 0
        assert _make_adapter({"message_merge_ms": 99999})._message_merge_ms == 5000
        assert _make_adapter({"message_merge_ms": 700})._message_merge_ms == 700

        yaml_extra = adapter._apply_yaml_config({}, {"message_merge_ms": 450})
        assert _make_adapter(yaml_extra)._message_merge_ms == 450

        monkeypatch.setenv("MAX_BOT_TOKEN", "test-token")
        monkeypatch.setenv("MAX_MESSAGE_MERGE_MS", "250")
        env_extra = adapter._env_enablement()
        assert _make_adapter(env_extra)._message_merge_ms == 250
        # Env overrides YAML value in extra
        assert _make_adapter({"message_merge_ms": 450})._message_merge_ms == 250


class TestMessageMergerBehavior:
    """MRG-002–004: immediate mode, coalescing, isolation, bypass, caps, teardown."""

    @pytest.mark.asyncio
    async def test_disabled_by_default_enqueues_immediately(self):
        a = _make_adapter({"message_merge_ms": 0})
        ev = _event(a, "hello", mid="m1")
        assert a._enqueue_event(ev) is True
        assert a._merge_buffers == {}
        assert a._message_queue.qsize() == 1
        assert a._message_queue.get_nowait() is ev

    @pytest.mark.asyncio
    async def test_coalesces_text_and_media_burst_from_same_sender(self):
        a = _make_adapter({"message_merge_ms": 40})
        completed: list[tuple[str, bool]] = []

        ev1 = _event(a, "", mid="m1", media_urls=["/tmp/p1.jpg"], media_types=["image/jpeg"])
        ev2 = _event(a, "", mid="m2", media_urls=["/tmp/p2.jpg"], media_types=["image/jpeg"])
        ev3 = _event(a, "caption line 1", mid="m3")
        ev4 = _event(
            a,
            "caption line 2",
            mid="m4",
            raw_message={"message": {"body": {"mid": "m4"}, "link": {"type": "reply", "mid": "prev"}}},
        )

        a._enqueue_event(ev1, on_complete=lambda ok: completed.append(("1", ok)))
        a._enqueue_event(ev2, on_complete=lambda ok: completed.append(("2", ok)))
        a._enqueue_event(ev3, on_complete=lambda ok: completed.append(("3", ok)))
        a._enqueue_event(ev4, on_complete=lambda ok: completed.append(("4", ok)))

        # Still buffered before debounce expires
        assert a._message_queue.qsize() == 0
        await asyncio.sleep(0.1)

        assert a._message_queue.qsize() == 1
        merged = a._message_queue.get_nowait()
        assert merged.text == "caption line 1\ncaption line 2"
        assert merged.media_urls == ["/tmp/p1.jpg", "/tmp/p2.jpg"]
        assert merged.media_types == ["image/jpeg", "image/jpeg"]
        assert merged.message_type == MessageType.TEXT
        assert merged.message_id == "m4"  # latest reply-anchor preserved consistently

        a._finish_event_completion(merged, True)
        assert completed == [("1", True), ("2", True), ("3", True), ("4", True)]

    @pytest.mark.asyncio
    async def test_different_users_in_same_group_never_merge(self):
        a = _make_adapter({"message_merge_ms": 40})
        a._enqueue_event(_event(a, "from 42", chat_id="chat:777", user_id="42", mid="m1"))
        a._enqueue_event(_event(a, "from 99", chat_id="chat:777", user_id="99", mid="m2"))

        await asyncio.sleep(0.1)
        assert a._message_queue.qsize() == 2
        first = a._message_queue.get_nowait()
        second = a._message_queue.get_nowait()
        assert {first.text, second.text} == {"from 42", "from 99"}

    @pytest.mark.asyncio
    async def test_slash_command_flushes_pending_and_bypasses(self):
        a = _make_adapter({"message_merge_ms": 500})
        a._enqueue_event(_event(a, "pending note", mid="m1"))
        assert a._message_queue.qsize() == 0

        a._enqueue_event(_event(a, "/status", mid="m2"))
        # Both must be in queue immediately, in arrival order
        assert a._message_queue.qsize() == 2
        assert a._message_queue.get_nowait().text == "pending note"
        assert a._message_queue.get_nowait().text == "/status"
        assert a._merge_buffers == {}

    @pytest.mark.asyncio
    async def test_pending_clarify_flushes_and_bypasses(self, monkeypatch):
        a = _make_adapter({"message_merge_ms": 500})
        a._http_client = AsyncMock()
        a.send = AsyncMock(return_value=adapter.SendResult(success=True, message_id="clar-msg"))
        monkeypatch.setattr(a, "_get_core_pending_clarify", lambda cid: cid == "clar-1")

        await a.send_clarify("user:42", "Where?", None, "clar-1", "sess-1")
        a._enqueue_event(_event(a, "my answer", mid="m1"))
        assert a._message_queue.qsize() == 1
        assert a._message_queue.get_nowait().text == "my answer"
        assert a._merge_buffers == {}

    @pytest.mark.asyncio
    async def test_hard_caps_flush_immediately_and_disconnect_cancels_timers(self):
        a = _make_adapter({"message_merge_ms": 2000})

        # 5-message cap flushes immediately
        for i in range(5):
            a._enqueue_event(_event(a, f"msg-{i}", mid=f"m-{i}"))
        assert a._message_queue.qsize() == 1
        batch = a._message_queue.get_nowait()
        assert batch.text == "msg-0\nmsg-1\nmsg-2\nmsg-3\nmsg-4"

        # 4000-char cap: exactly 4000 combined chars flushes immediately
        a._enqueue_event(_event(a, "a" * 2000, mid="c1"))
        assert a._message_queue.qsize() == 0
        a._enqueue_event(_event(a, "b" * 1999, mid="c2"))
        assert a._message_queue.qsize() == 1
        assert len(a._message_queue.get_nowait().text) == 4000

        # A message that would overflow the cap flushes the buffered batch first
        a._enqueue_event(_event(a, "c" * 3000, mid="o1"))
        a._enqueue_event(_event(a, "d" * 1500, mid="o2"))
        assert a._message_queue.qsize() == 1
        assert a._message_queue.get_nowait().text == "c" * 3000
        assert len(a._merge_buffers) == 1  # "d" * 1500 still debouncing
        a._cancel_merge_buffers()

        # Pending buffer cancelled cleanly by disconnect()
        cancelled_cb: list[bool] = []
        a._enqueue_event(
            _event(a, "dangling", mid="d1"),
            on_complete=lambda ok: cancelled_cb.append(ok),
        )
        assert len(a._merge_buffers) == 1
        await a.disconnect()
        assert a._merge_buffers == {}
        assert a._message_queue.qsize() == 0
        assert cancelled_cb == [False]
