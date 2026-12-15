"""Tests for MAX API 2026 hardening (A26-001..004)."""
from __future__ import annotations

import pytest
from max.mixins.base import (
    MaxApiResponseError,
    check_max_json_response,
    truncate_filename,
)


def test_a26_001_check_max_json_response_raises_on_soft_error():
    assert check_max_json_response({"success": True, "message": {"body": {"mid": "m1"}}})["success"] is True
    assert check_max_json_response({"message": {"body": {"mid": "m1"}}}) == {"message": {"body": {"mid": "m1"}}}
    with pytest.raises(MaxApiResponseError) as exc_info:
        check_max_json_response({"success": False, "code": "chat.denied", "message": "Bot kicked"})
    assert exc_info.value.code == "chat.denied"
    assert "Bot kicked" in str(exc_info.value)


@pytest.mark.asyncio
async def test_a26_001_send_treats_http_200_success_false_as_failure(make_adapter, max_api):
    a = make_adapter()
    max_api.route("POST", "/messages", json_body={"success": False, "code": "proto.payload", "message": "bad"})
    result = await a.send("user:42", "hello")
    assert result.success is False


@pytest.mark.asyncio
async def test_a26_002_forwarded_message_prefix_expanded(make_adapter):
    a = make_adapter(extra={"allowed_users": ["42"]})
    update = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "chat_id": 100, "user_id": 42},
            "body": {"mid": "m-fwd-1", "text": "Summarize this please"},
            "link": {
                "type": "forward",
                "sender": {"name": "Bob"},
                "message": {"body": {"text": "Deploy finishes at 18:00 UTC"}},
            },
        },
    }
    event = await a._on_message_created(update)
    assert event is not None
    assert "[Forwarded from Bob]:\nDeploy finishes at 18:00 UTC" in event.text
    assert event.text.endswith("Summarize this please")


@pytest.mark.asyncio
async def test_rply_004_reply_link_prefix_expanded(make_adapter):
    """RPLY-004: a reply must carry the quoted LinkedMessage text into the turn."""
    a = make_adapter(extra={"allowed_users": ["42"]})
    update = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "chat_id": 100, "user_id": 42},
            "body": {"mid": "m-reply-1", "text": "пришли эту таблицу ещё раз"},
            "link": {
                "type": "reply",
                "mid": "m-quote-9",
                "sender": {"name": "Hermes", "is_bot": True},
                "message": {"body": {"mid": "m-quote-9", "text": "| A | B |\n|---|---|\n| 1 | 2 |"}},
            },
        },
    }
    event = await a._on_message_created(update)
    assert event is not None
    assert "[Replying to Hermes]:" in event.text
    assert "| A | B |" in event.text
    assert event.text.endswith("пришли эту таблицу ещё раз")


@pytest.mark.asyncio
async def test_rply_004_reply_link_attachment_only_and_bare_link(make_adapter):
    a = make_adapter(extra={"allowed_users": ["42"]})
    # Media-only original: placeholder is used.
    update_media = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "chat_id": 100, "user_id": 42},
            "body": {"mid": "m-reply-2", "text": "что на фото?"},
            "link": {
                "type": "reply",
                "sender": {"name": "Bob"},
                "message": {"body": {"attachments": [{"type": "image"}]}},
            },
        },
    }
    event = await a._on_message_created(update_media)
    assert event is not None
    assert "[Replying to Bob]:\n[image]" in event.text
    # Bare link (mid only, no embedded message): text stays untouched.
    update_bare = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "chat_id": 100, "user_id": 42},
            "body": {"mid": "m-reply-3", "text": "plain"},
            "link": {"type": "reply", "mid": "m-quote-3"},
        },
    }
    event_bare = await a._on_message_created(update_bare)
    assert event_bare is not None and event_bare.text == "plain"


@pytest.mark.asyncio
async def test_rply_004_reply_with_slash_command_preserves_command(make_adapter):
    from unittest.mock import AsyncMock

    a = make_adapter(extra={"allowed_users": ["42"]})
    a.send = AsyncMock()
    update_cmd = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "chat_id": 100, "user_id": 42},
            "body": {"mid": "m-reply-cmd-1", "text": "/sessions"},
            "link": {
                "type": "reply",
                "mid": "m-quote-1",
                "sender": {"name": "Hermes", "is_bot": True},
                "message": {"body": {"mid": "m-quote-1", "text": "hello"}},
            },
        },
    }
    ev = await a._on_message_created(update_cmd)
    assert ev is not None and ev.text == "/sessions"

    update_mute = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42, "name": "Alice"},
            "recipient": {"chat_type": "dialog", "chat_id": 100, "user_id": 42},
            "body": {"mid": "m-reply-cmd-2", "text": "/mute 30m"},
            "link": {
                "type": "reply",
                "mid": "m-quote-1",
                "sender": {"name": "Hermes", "is_bot": True},
                "message": {"body": {"mid": "m-quote-1", "text": "hello"}},
            },
        },
    }
    assert await a._on_message_created(update_mute) is None
    assert "user:42" in a._chat_muted_until


def test_a26_003_truncate_filename_preserves_extension():
    short = "report.pdf"
    assert truncate_filename(short, 200) == short
    long_name = ("a" * 240) + ".tar.gz"
    truncated = truncate_filename(long_name, 200)
    assert len(truncated) == 200
    assert truncated.endswith(".gz")
    long_pdf = ("b" * 220) + ".pdf"
    truncated_pdf = truncate_filename(long_pdf, 200)
    assert len(truncated_pdf) == 200
    assert truncated_pdf.endswith(".pdf")


@pytest.mark.asyncio
async def test_a26_004_disable_link_preview_query_param(make_adapter, max_api):
    a_off = make_adapter()
    await a_off.send("user:42", "See https://example.com")
    assert "disable_link_preview" not in max_api.params(max_api.calls("POST", "/messages")[-1])

    a_on = make_adapter(extra={"disable_link_preview": True})
    await a_on.send("user:42", "See https://example.com")
    assert max_api.params(max_api.calls("POST", "/messages")[-1]).get("disable_link_preview") == "true"

    await a_on.send_buttons("user:42", "Link", [{"type": "callback", "text": "OK", "payload": "ok"}])
    assert max_api.params(max_api.calls("POST", "/messages")[-1]).get("disable_link_preview") == "true"
