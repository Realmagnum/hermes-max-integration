"""Unit tests for owner-only interactive /maxsettings panel (MST-001–005)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import httpx
import pytest
from gateway.config import PlatformConfig

import adapter


def _msg_update(text: str, *, user_id: int = 42, chat_id: int | None = None) -> dict:
    recipient: dict = {"chat_type": "dialog"} if chat_id is None else {"chat_id": chat_id}
    update: dict = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": user_id, "name": f"User {user_id}"},
            "recipient": recipient,
            "body": {"mid": f"in-{user_id}", "text": text},
        },
    }
    if chat_id is not None:
        update["chat"] = {"chat_id": chat_id, "title": "Group"}
    return update


def _cb_update(payload: str, *, user_id: int = 42, mid: str = "mid-panel", chat_id: int | None = None) -> dict:
    recipient: dict = {"chat_type": "dialog"} if chat_id is None else {"chat_id": chat_id}
    return {
        "update_type": "message_callback",
        "callback": {"payload": payload, "user": {"user_id": user_id}},
        "message": {
            "recipient": recipient,
            "body": {"mid": mid},
        },
    }


def _make_adapter(max_api, *, extra: dict | None = None):
    cfg = PlatformConfig(
        enabled=True,
        token="test-token",
        extra={"token": "test-token", "allowed_users": ["42"], **(extra or {})},
    )
    inst = adapter.MaxAdapter(cfg)
    inst._http_client = max_api.client()
    return inst


class TestMaxSettingsCommandAndAuth:
    """MST-001: command registration and owner-only fail-closed authorization."""

    @pytest.mark.asyncio
    async def test_maxsettings_registered_in_bot_commands(self, max_api):
        max_api.route("PATCH", "/me/commands", json_body={"success": True})
        a = _make_adapter(max_api)
        assert await a._set_bot_commands() is True
        calls = max_api.calls("PATCH", "/me/commands")
        assert len(calls) == 1
        body = json.loads(calls[0].content)
        names = [cmd["name"] for cmd in body["commands"]]
        assert "maxsettings" in names
        assert len(names) <= 32

    @pytest.mark.asyncio
    async def test_prefix_not_intercepted(self, max_api):
        a = _make_adapter(max_api)
        ev = await a._on_message_created(_msg_update("/maxsettingsXYZ", user_id=42))
        assert ev is not None and ev.text == "/maxsettingsXYZ"

    @pytest.mark.asyncio
    async def test_open_bot_without_explicit_owner_denies_all(self, max_api):
        a = _make_adapter(max_api, extra={"allow_all_users": True, "allowed_users": ["42"]})
        a._post_interactive = AsyncMock()
        a.send = AsyncMock()
        res = await a._on_message_created(_msg_update("/maxsettings", user_id=42))
        assert res is None
        a._post_interactive.assert_not_awaited()
        a.send.assert_awaited_once()
        assert a._pending_interactions["maxcfg"] == {}

    @pytest.mark.asyncio
    async def test_open_bot_with_explicit_owner_allows_only_owner(self, max_api):
        max_api.route("POST", "/messages", json_body={"message": {"body": {"mid": "mid-cfg-1"}}})
        a = _make_adapter(
            max_api,
            extra={
                "allow_all_users": True,
                "cross_session_users": ["42"],
                "group_policy": "open",
            },
        )
        # Non-owner in group is denied
        a.send = AsyncMock()
        await a._on_message_created(_msg_update("/maxsettings", user_id=99, chat_id=-100))
        assert a._pending_interactions["maxcfg"] == {}
        assert max_api.calls("POST", "/messages") == []

        # Explicit owner in group opens panel
        await a._on_message_created(_msg_update("/maxsettings", user_id=42, chat_id=-100))
        assert len(a._pending_interactions["maxcfg"]) == 1
        rec = next(iter(a._pending_interactions["maxcfg"].values()))
        assert rec["owner_user_id"] == "42"
        assert rec["chat_id"] == "chat:-100"
        assert rec["message_id"] == "mid-cfg-1"


class TestMaxSettingsTogglesAndSecurity:
    """MST-002–004: in-place PUT toggles, fallback, close, and security checks."""

    @pytest.mark.asyncio
    async def test_all_five_toggles_edit_in_place_and_close(self, max_api):
        max_api.route("POST", "/messages", json_body={"message": {"body": {"mid": "mid-cfg"}}})
        max_api.route("PUT", "/messages", json_body={"success": True})
        max_api.route("DELETE", "/messages", json_body={"success": True})

        clock = [1000.0]
        a = _make_adapter(max_api)
        a._callback_clock = lambda: clock[0]

        assert a._table_as_image is False
        assert a._table_layout == "auto"
        assert a._voice_after_text is False
        assert a._sessions_resume_full_tail is True
        assert a._sessions_default_all is False

        await a._on_message_created(_msg_update("/maxsettings", user_id=42))
        iid = next(iter(a._pending_interactions["maxcfg"]))
        post_body = json.loads(max_api.calls("POST", "/messages")[0].content)
        buttons = post_body["attachments"][0]["payload"]["buttons"]
        assert len(buttons) == 6
        assert all(len(row) == 1 for row in buttons)
        assert "test-token" not in post_body["text"]

        async def tap(action: str):
            nonlocal iid
            clock[0] += 10.0
            await a._on_callback(_cb_update(f"maxcfg:{iid}:{action}", user_id=42, mid="mid-cfg"))
            iid = next(iter(a._pending_interactions["maxcfg"]))
            return a._pending_interactions["maxcfg"][iid]

        rec = await tap("table_image")
        assert a._table_as_image is True
        assert rec["expires_at"] == 1010.0 + 900.0

        await tap("table_layout")
        assert a._table_layout == "table"
        await tap("table_layout")
        assert a._table_layout == "cards"
        await tap("table_layout")
        assert a._table_layout == "auto"

        await tap("voice_after_text")
        assert a._voice_after_text is True

        await tap("resume_tail")
        assert a._sessions_resume_full_tail is False

        await tap("sessions_all")
        assert a._sessions_default_all is True

        # Every toggle used PUT /messages on the same message_id without extra POSTs
        assert len(max_api.calls("PUT", "/messages")) == 7
        assert len(max_api.calls("POST", "/messages")) == 1
        assert all(max_api.params(c)["message_id"] == "mid-cfg" for c in max_api.calls("PUT", "/messages"))

        # Close deletes panel and drops state
        await a._on_callback(_cb_update(f"maxcfg:{iid}:close", user_id=42, mid="mid-cfg"))
        assert a._pending_interactions["maxcfg"] == {}
        assert len(max_api.calls("DELETE", "/messages")) == 1

    @pytest.mark.asyncio
    async def test_edit_failure_falls_back_to_send_before_delete_and_double_failure_rolls_back(self, max_api):
        max_api.route("POST", "/messages", json_body={"message": {"body": {"mid": "mid-1"}}})
        max_api.route("PUT", "/messages", status=500, json_body={"error": "refused"})
        max_api.route("DELETE", "/messages", json_body={"success": True})

        a = _make_adapter(max_api)
        await a._on_message_created(_msg_update("/maxsettings", user_id=42))
        iid1 = next(iter(a._pending_interactions["maxcfg"]))

        # Replace POST route with new message_id for fallback
        max_api.route("POST", "/messages", json_body={"message": {"body": {"mid": "mid-2"}}})
        await a._on_callback(_cb_update(f"maxcfg:{iid1}:voice_after_text", user_id=42, mid="mid-1"))
        assert a._voice_after_text is True
        iid2 = next(iter(a._pending_interactions["maxcfg"]))
        assert a._pending_interactions["maxcfg"][iid2]["message_id"] == "mid-2"
        del_calls = max_api.calls("DELETE", "/messages")
        assert len(del_calls) == 1 and max_api.params(del_calls[0])["message_id"] == "mid-1"

        # Double failure (both PUT and POST fail) preserves attribute and old interaction
        def _fail_post(request):
            return httpx.Response(500, json={"error": "down"})

        max_api.route("POST", "/messages", status=500, json_body={"error": "down"})
        await a._on_callback(_cb_update(f"maxcfg:{iid2}:voice_after_text", user_id=42, mid="mid-2"))
        assert a._voice_after_text is True  # rolled back
        assert iid2 in a._pending_interactions["maxcfg"]
        assert a._pending_interactions["maxcfg"][iid2]["message_id"] == "mid-2"

    @pytest.mark.asyncio
    async def test_foreign_stale_expired_and_malformed_callbacks_fail_closed(self, max_api):
        max_api.route("POST", "/messages", json_body={"message": {"body": {"mid": "mid-cfg"}}})
        max_api.route("PUT", "/messages", json_body={"success": True})

        clock = [100.0]
        a = _make_adapter(
            max_api,
            extra={"allowed_users": ["42", "99"], "cross_session_users": ["42"], "group_policy": "open"},
        )
        a._callback_clock = lambda: clock[0]

        await a._on_message_created(_msg_update("/maxsettings", user_id=42, chat_id=-777))
        iid = next(iter(a._pending_interactions["maxcfg"]))

        # Foreign user in group
        await a._on_callback(_cb_update(f"maxcfg:{iid}:table_image", user_id=99, mid="mid-cfg", chat_id=-777))
        # Stale message_id
        await a._on_callback(_cb_update(f"maxcfg:{iid}:table_image", user_id=42, mid="mid-stale", chat_id=-777))
        # Malformed payload
        await a._on_callback(_cb_update(f"maxcfg:{iid}:table_image:extra", user_id=42, mid="mid-cfg", chat_id=-777))
        await a._on_callback(_cb_update(f"maxcfg:{iid}:unknown", user_id=42, mid="mid-cfg", chat_id=-777))

        assert a._table_as_image is False
        assert iid in a._pending_interactions["maxcfg"]
        assert max_api.calls("PUT", "/messages") == []

        # Expired (>900s) is rejected and pruned
        clock[0] += 901.0
        await a._on_callback(_cb_update(f"maxcfg:{iid}:table_image", user_id=42, mid="mid-cfg", chat_id=-777))
        assert a._table_as_image is False
        assert a._pending_interactions["maxcfg"] == {}
        assert max_api.calls("PUT", "/messages") == []
