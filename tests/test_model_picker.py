"""Tests for model picker interactive buttons."""

import time
from unittest.mock import AsyncMock, MagicMock

import pytest

import adapter


def _picker_state(**overrides) -> dict:
    """A live picker session shaped exactly like ``send_model_picker`` writes it."""
    now = time.monotonic()
    state = {
        "provider_msg_id": "mid-provider",
        "providers": [],
        "session_key": "test",
        "on_model_selected": None,
        "current_model": "gpt-4",
        "current_provider": "openrouter",
        "owner_user_id": "42",
        "created_at": now,
        "updated_at": now,
    }
    state.update(overrides)
    return state


def _callback(payload: str, *, user_id=42, mid=None, chat_id=None) -> dict:
    """MAX ``message_callback`` update for a button tap.

    *mid* is the id of the message the button is attached to (MAX sends it in
    ``message.body.mid``); *chat_id* makes the tap look like a group tap.
    """
    update: dict = {
        "update_type": "message_callback",
        "callback": {"payload": payload, "user": {"user_id": user_id}},
    }
    if mid is not None or chat_id is not None:
        message: dict = {}
        if chat_id is not None:
            message["recipient"] = {"chat_id": chat_id}
        if mid is not None:
            message["body"] = {"mid": mid}
        update["message"] = message
    return update


class TestSendModelPicker:
    """Tests for send_model_picker."""

    def _make_adapter(self):
        from gateway.config import PlatformConfig
        cfg = PlatformConfig(enabled=True, token="test-token", extra={"token": "test-token", "allowed_users": ["42", "99"]})
        a = adapter.MaxAdapter(cfg)
        a._http_client = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"message": {"body": {"mid": "mid-picker"}}}
        a._http_client.post = AsyncMock(return_value=mock_resp)
        return a

    @pytest.mark.asyncio
    async def test_sends_provider_buttons(self):
        a = self._make_adapter()
        providers = [
            {"slug": "openrouter", "name": "OpenRouter", "models": ["gpt-4", "claude-3"], "is_current": True},
            {"slug": "deepseek", "name": "DeepSeek", "models": ["deepseek-v3"], "is_current": False},
        ]

        async def on_selected(chat_id, model_id, provider_slug):
            return f"Switched to {model_id}"

        result = await a.send_model_picker(
            chat_id="user:42",
            providers=providers,
            current_model="gpt-4",
            current_provider="openrouter",
            session_key="test-session",
            on_model_selected=on_selected,
        )
        assert result.success is True
        assert "user:42" in a._model_picker_state

        state = a._model_picker_state["user:42"]
        assert state["providers"] == providers
        assert state["session_key"] == "test-session"

        # Verify buttons
        call_args = a._http_client.post.call_args
        body = call_args[1]["json"]
        buttons = body["attachments"][0]["payload"]["buttons"]
        # OpenRouter + DeepSeek = 2 providers, 2 per row → 1 row + 1 row for Cancel button
        assert len(buttons) == 2
        assert buttons[0][0]["text"] == "OpenRouter ✅"
        assert buttons[0][1]["text"] == "DeepSeek"
        assert buttons[1][0]["text"] == "🔴 Cancel"

    @pytest.mark.asyncio
    async def test_session_bound_to_owner_and_message(self):
        """A new session records its owner, its message and a live timestamp."""
        a = self._make_adapter()

        async def on_selected(chat_id, model_id, provider_slug):
            return "ok"

        await a.send_model_picker(
            chat_id="user:42", providers=[{"slug": "p", "name": "P", "models": []}],
            current_model="m", current_provider="p", session_key="s",
            on_model_selected=on_selected, metadata={"reply_to_message_id": "mid-reply"},
        )

        state = a._model_picker_state["user:42"]
        assert state["provider_msg_id"] == "mid-picker"
        assert state["owner_user_id"] == "42"  # derived from the DM chat id
        assert state["updated_at"] == state["created_at"]

    @pytest.mark.asyncio
    async def test_group_session_owner_from_metadata(self):
        """Core metadata wins when it carries an identity; a group id alone carries none."""
        a = self._make_adapter()

        async def on_selected(chat_id, model_id, provider_slug):
            return "ok"

        await a.send_model_picker(
            chat_id="chat:777", providers=[], current_model="m", current_provider="p",
            session_key="s", on_model_selected=on_selected, metadata={"user_id": 7},
        )
        assert a._model_picker_state["chat:777"]["owner_user_id"] == "7"

        a._http_client.post.reset_mock()
        result = await a.send_model_picker(
            chat_id="chat:777", providers=[], current_model="m", current_provider="p",
            session_key="unknown-session", on_model_selected=on_selected,
        )
        assert not result.success
        a._http_client.post.assert_not_called()
        assert a._model_picker_state["chat:777"]["owner_user_id"] == "7"

    @pytest.mark.asyncio
    async def test_no_client(self):
        from gateway.config import PlatformConfig
        cfg = PlatformConfig(enabled=True, token="test-token")
        a = adapter.MaxAdapter(cfg)
        a._http_client = None
        result = await a.send_model_picker(
            chat_id="user:42", providers=[], current_model="",
            current_provider="", session_key="", on_model_selected=None,
        )
        assert result.success is False


class TestModelCallback:
    """Tests for model callback dispatch."""

    def _make_adapter(self):
        from gateway.config import PlatformConfig
        cfg = PlatformConfig(enabled=True, token="test-token", extra={"token": "test-token", "allowed_users": ["42", "99"]})
        a = adapter.MaxAdapter(cfg)
        a._http_client = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"message": {"body": {"mid": "mid-models"}}}
        a._http_client.post = AsyncMock(return_value=mock_resp)
        a._http_client.put = AsyncMock(return_value=MagicMock(status_code=200, json=MagicMock(return_value={"success": True})))
        a._http_client.delete = AsyncMock(return_value=mock_resp)
        return a

    @pytest.mark.asyncio
    async def test_provider_selection_callback(self):
        a = self._make_adapter()

        async def on_selected(chat_id, model_id, provider_slug):
            return f"OK {model_id}"

        a._model_picker_state["user:42"] = _picker_state(
            provider_msg_id="mid-001",
            providers=[
                {"slug": "deepseek", "name": "DeepSeek", "models": ["deepseek-v3"], "is_current": False},
            ],
            on_model_selected=on_selected,
        )

        payload = _callback("model:provider:deepseek", mid="mid-001")
        result = await a._on_callback(payload)
        # Provider selection just shows models, returns None (no text response)
        assert result is None
        # PCK-002: _edit_interactive updates the existing message in place
        a._http_client.put.assert_called_once()
        a._http_client.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_model_pick_callback(self):
        a = self._make_adapter()

        async def on_selected(chat_id, model_id, provider_slug):
            return f"✅ Switched to `{model_id}` via {provider_slug}"

        a._model_picker_state["user:42"] = _picker_state(
            provider_msg_id="mid-provider",
            model_msg_id="mid-models",
            providers=[],
            on_model_selected=on_selected,
        )

        a.send = AsyncMock()
        a.delete_message = AsyncMock(return_value=MagicMock(success=True))

        payload = _callback("model:pick:deepseek-v3:deepseek", mid="mid-models")
        result = await a._on_callback(payload)
        assert result is None  # Returns None after sending confirmation
        # Should have sent confirmation message
        a.send.assert_called_once()
        assert "deepseek-v3" in a.send.call_args[0][1]

        # Should have deleted both old messages
        a.delete_message.assert_any_call("user:42", "mid-models")
        a.delete_message.assert_any_call("user:42", "mid-provider")

        # State should be cleared
        assert "user:42" not in a._model_picker_state

    @pytest.mark.asyncio
    async def test_back_callback(self):
        a = self._make_adapter()

        a._model_picker_state["user:42"] = _picker_state(
            provider_msg_id="mid-provider",
            model_msg_id="mid-models",
            providers=[
                {"slug": "openrouter", "name": "OpenRouter", "models": [], "is_current": True},
            ],
            on_model_selected=None,
        )

        a.delete_message = AsyncMock(return_value=MagicMock(success=True))
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"message": {"body": {"mid": "mid-provider-new"}}}
        a._http_client.post = AsyncMock(return_value=mock_resp)

        payload = _callback("model:back", mid="mid-models")
        result = await a._on_callback(payload)
        assert result is None

        # PCK-002: edits mid-models in place and cleans up superseded mid-provider
        a._http_client.put.assert_called_once()
        a._http_client.post.assert_not_called()
        a.delete_message.assert_called_once_with("user:42", "mid-provider")
        # State should be preserved with provider_msg_id pointing to the edited message
        assert "user:42" in a._model_picker_state
        assert a._model_picker_state["user:42"]["provider_msg_id"] == "mid-models"
        assert a._model_picker_state["user:42"]["model_msg_id"] == ""

    @pytest.mark.asyncio
    async def test_unknown_model_callback(self):
        a = self._make_adapter()
        payload = _callback("model:unknown:stuff")
        result = await a._on_callback(payload)
        assert result is None

    @pytest.mark.asyncio
    async def test_pagination_with_many_models(self):
        """Test that providers with >15 models show pagination buttons."""
        a = self._make_adapter()

        # Create provider with 20 models (should show 2 pages)
        providers = [
            {
                "slug": "bigprovider",
                "name": "BigProvider",
                "models": [f"model-{i:02d}" for i in range(20)],
                "is_current": False,
            },
        ]

        async def on_selected(chat_id, model_id, provider_slug):
            return f"Switched to {model_id}"

        a._model_picker_state["user:42"] = _picker_state(
            provider_msg_id="mid-001", providers=providers, on_model_selected=on_selected,
            current_model="model-00", current_provider="bigprovider",
        )

        a.edit_message = AsyncMock()

        # Select provider
        payload = _callback("model:provider:bigprovider", mid="mid-001")
        result = await a._on_callback(payload)
        assert result is None

        # Get the edited buttons (PCK-002)
        put_call = a._http_client.put.call_args
        body = put_call[1]["json"]
        buttons = body["attachments"][0]["payload"]["buttons"]

        # Should have 20 model buttons + Prev/Next + Back
        # First page: 10 models (PAGE_SIZE = 10)
        model_buttons = [b for row in buttons for b in row if "model:pick" in b.get("payload", "")]
        assert len(model_buttons) == 10  # First page

        # Should have pagination buttons
        nav_buttons = [b for row in buttons for b in row if "model:page" in b.get("payload", "")]
        assert len(nav_buttons) == 1  # Only Next on first page
        assert nav_buttons[0]["payload"] == "model:page:bigprovider:1"

        # Should have Back button
        back_buttons = [b for row in buttons for b in row if b.get("payload") == "model:back"]
        assert len(back_buttons) == 1

    @pytest.mark.asyncio
    async def test_provider_selection_deletes_old_message(self):
        """PICKER-TRANS-01: Selecting provider deletes provider message and sets model_msg_id."""
        a = self._make_adapter()
        a.delete_message = AsyncMock(return_value=True)

        providers = [
            {
                "slug": "p1",
                "name": "P1",
                "models": ["m1", "m2"],
                "is_current": False,
            },
        ]

        a._model_picker_state["user:42"] = _picker_state(
            provider_msg_id="mid-provider-1", providers=providers,
        )

        payload = _callback("model:provider:p1", mid="mid-provider-1")
        await a._on_callback(payload)

        # PCK-002: provider message is edited in place into model list; no delete
        a._http_client.put.assert_called_once()
        a.delete_message.assert_not_called()

        state = a._model_picker_state["user:42"]
        assert state["provider_msg_id"] == ""
        assert state["model_msg_id"] == "mid-provider-1"

    @pytest.mark.asyncio
    async def test_page_navigation(self):
        """Test page navigation buttons."""
        a = self._make_adapter()

        providers = [
            {
                "slug": "bigprovider",
                "name": "BigProvider",
                "models": [f"model-{i:02d}" for i in range(20)],
                "is_current": False,
            },
        ]

        async def on_selected(chat_id, model_id, provider_slug):
            return f"Switched to {model_id}"

        a._model_picker_state["user:42"] = _picker_state(
            provider_msg_id="mid-provider", model_msg_id="mid-models",
            providers=providers, on_model_selected=on_selected,
            current_model="model-00", current_provider="bigprovider",
        )

        a.delete_message = AsyncMock(return_value=MagicMock(success=True))

        # Navigate to page 2
        payload = _callback("model:page:bigprovider:1", mid="mid-models")
        result = await a._on_callback(payload)
        assert result is None

        # PCK-002: edits mid-models in place without deleting
        a._http_client.put.assert_called_once()
        a.delete_message.assert_not_called()
        a._http_client.post.assert_not_called()

        # Get the edited buttons
        put_call = a._http_client.put.call_args
        body = put_call[1]["json"]
        buttons = body["attachments"][0]["payload"]["buttons"]

        # Second page: models 10-19 (10 models with PAGE_SIZE=10)
        model_buttons = [b for row in buttons for b in row if "model:pick" in b.get("payload", "")]
        assert len(model_buttons) == 10  # Second page has 10 models

        # Should have Prev button (no Next on last page)
        nav_buttons = [b for row in buttons for b in row if "model:page" in b.get("payload", "")]
        assert len(nav_buttons) == 1  # Only Prev
        assert nav_buttons[0]["payload"] == "model:page:bigprovider:0"

    @pytest.mark.asyncio
    async def test_pck_003_edit_failure_falls_back_to_send_before_delete(self):
        """PCK-003: when PUT edit fails, send new page first and only then delete old message."""
        a = self._make_adapter()
        events: list[str] = []
        a._http_client.put = AsyncMock(side_effect=RuntimeError("edit refused"))

        async def _post_side_effect(*args, **kwargs):
            events.append("post")
            resp = MagicMock(status_code=200)
            resp.json.return_value = {"message": {"body": {"mid": "mid-page-2"}}}
            return resp

        async def _del_side_effect(chat_id, mid):
            events.append(f"delete:{mid}")
            return MagicMock(success=True)

        a._http_client.post = AsyncMock(side_effect=_post_side_effect)
        a.delete_message = AsyncMock(side_effect=_del_side_effect)
        providers = [{"slug": "p", "name": "P", "models": [f"m-{i}" for i in range(15)], "is_current": False}]
        a._model_picker_state["user:42"] = _picker_state(
            provider_msg_id="", model_msg_id="mid-page-1", providers=providers,
            selected_provider="p", model_page=0, model_total_pages=2,
        )

        await a._on_callback(_callback("model:page:p:1", mid="mid-page-1"))
        assert events == ["post", "delete:mid-page-1"]
        assert a._model_picker_state["user:42"]["model_msg_id"] == "mid-page-2"
        assert a._model_picker_state["user:42"]["model_page"] == 1

    @pytest.mark.asyncio
    async def test_pck_003_double_failure_preserves_existing_picker_and_state(self):
        """PCK-003 / PICKER-01: if both edit and send fail, old picker is not deleted and state rolls back."""
        a = self._make_adapter()
        a._http_client.put = AsyncMock(side_effect=RuntimeError("edit refused"))
        a._http_client.post = AsyncMock(side_effect=RuntimeError("network down"))
        a.delete_message = AsyncMock(return_value=MagicMock(success=True))
        providers = [{"slug": "p", "name": "P", "models": [f"m-{i}" for i in range(15)], "is_current": False}]
        a._model_picker_state["user:42"] = _picker_state(
            provider_msg_id="", model_msg_id="mid-page-1", providers=providers,
            selected_provider="p", model_page=0, model_total_pages=2,
        )

        await a._on_callback(_callback("model:page:p:1", mid="mid-page-1"))
        a.delete_message.assert_not_called()
        assert a._model_picker_state["user:42"]["model_msg_id"] == "mid-page-1"
        assert a._model_picker_state["user:42"]["model_page"] == 0


class TestModelPickerIsolation:
    """CODE-06: picker sessions are bound to their owner, their message and a TTL."""

    def _make_adapter(self):
        from gateway.config import PlatformConfig
        cfg = PlatformConfig(enabled=True, token="test-token", extra={"token": "test-token", "allowed_users": ["42", "99"], "group_policy": "open"})
        a = adapter.MaxAdapter(cfg)
        a._http_client = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"message": {"body": {"mid": "mid-new-models"}}}
        a._http_client.post = AsyncMock(return_value=mock_resp)
        a._http_client.put = AsyncMock(return_value=MagicMock(status_code=200, json=MagicMock(return_value={"success": True})))
        a.send = AsyncMock()
        a.delete_message = AsyncMock(return_value=MagicMock(success=True))
        return a

    @staticmethod
    def _providers() -> list:
        return [{"slug": "deepseek", "name": "DeepSeek", "models": ["deepseek-v3"], "is_current": False}]

    # ── owner binding ────────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_second_user_cannot_drive_group_picker(self):
        """An unowned group session cannot be claimed by either tapper."""
        a = self._make_adapter()
        calls = []

        async def on_selected(chat_id, model_id, provider_slug):
            calls.append((chat_id, model_id, provider_slug))
            return "switched"

        # Neither user can claim a session with no original requester.
        a._model_picker_state["chat:777"] = _picker_state(
            owner_user_id="", provider_msg_id="mid-live", model_msg_id="mid-models",
            providers=self._providers(), on_model_selected=on_selected,
        )
        await a._on_callback(_callback("model:pick:deepseek-v3:deepseek", user_id=42, mid="mid-models", chat_id=777))
        await a._on_callback(_callback("model:pick:deepseek-v3:deepseek", user_id=99, mid="mid-models", chat_id=777))
        assert calls == []
        assert a._model_picker_state["chat:777"]["owner_user_id"] == ""

        # A picker explicitly bound to the requester refuses the stranger.
        a._model_picker_state["chat:777"] = _picker_state(
            owner_user_id="42", provider_msg_id="mid-live", model_msg_id="mid-models",
            providers=self._providers(), on_model_selected=on_selected,
        )
        await a._on_callback(_callback("model:pick:deepseek-v3:deepseek", user_id=99, mid="mid-models", chat_id=777))
        assert len(calls) == 0  # the stranger's tap changed nothing
        assert "chat:777" in a._model_picker_state  # session still live for its owner

        # The owner can still use it.
        await a._on_callback(_callback("model:pick:deepseek-v3:deepseek", user_id=42, mid="mid-models", chat_id=777))
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_dm_session_not_reachable_from_another_user(self):
        """A DM session is keyed by its user, so another user's tap finds no session."""
        a = self._make_adapter()
        a._model_picker_state["user:42"] = _picker_state(
            owner_user_id="42", provider_msg_id="mid-live", providers=self._providers(),
        )

        await a._on_callback(_callback("model:provider:deepseek", user_id=99, mid="mid-live"))
        a._http_client.post.assert_not_called()
        assert "user:42" in a._model_picker_state

    # ── message binding ──────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_superseded_message_cannot_apply_new_session(self):
        """A button on an old picker message is inert once a newer picker exists."""
        a = self._make_adapter()
        providers = self._providers()

        # Old picker message (replaced on screen, not necessarily deleted).
        a._model_picker_state["chat:777"] = _picker_state(
            owner_user_id="42", provider_msg_id="mid-old", providers=providers,
        )
        # The user ran /model again: new session, new message id, same chat key.
        a._model_picker_state["chat:777"] = _picker_state(
            owner_user_id="42", provider_msg_id="mid-new", providers=providers,
        )

        await a._on_callback(_callback("model:provider:deepseek", user_id=42, mid="mid-old", chat_id=777))
        a._http_client.put.assert_not_called()
        a._http_client.post.assert_not_called()  # stale tap ignored

        await a._on_callback(_callback("model:provider:deepseek", user_id=42, mid="mid-new", chat_id=777))
        a._http_client.put.assert_called_once()  # live message still works

    @pytest.mark.asyncio
    async def test_stale_pick_after_model_list_replaced(self):
        """Pagination replaces the model message; taps on the replaced one are ignored."""
        a = self._make_adapter()
        calls = []

        async def on_selected(chat_id, model_id, provider_slug):
            calls.append(model_id)
            return "ok"

        a._model_picker_state["user:42"] = _picker_state(
            owner_user_id="42", provider_msg_id="mid-provider", model_msg_id="mid-page2",
            providers=[{"slug": "p", "name": "P", "models": ["m1"], "is_current": False}],
            on_model_selected=on_selected,
        )

        await a._on_callback(_callback("model:pick:m1:p", user_id=42, mid="mid-page1"))
        assert calls == []
        assert "user:42" in a._model_picker_state

        await a._on_callback(_callback("model:pick:m1:p", user_id=42, mid="mid-page2"))
        assert calls == ["m1"]

    @pytest.mark.asyncio
    async def test_tap_without_message_id_is_inert(self):
        """A callback without a bound message cannot act on a newer picker."""
        a = self._make_adapter()
        a._model_picker_state["user:42"] = _picker_state(
            owner_user_id="42", provider_msg_id="mid-001", providers=self._providers(),
        )
        await a._on_callback(_callback("model:provider:deepseek", user_id=42))
        a._http_client.post.assert_not_called()
        assert "user:42" in a._model_picker_state

    @pytest.mark.asyncio
    async def test_stale_tap_does_not_bind_unowned_group_session(self):
        """A stale button must not be able to claim an unowned group session."""
        a = self._make_adapter()
        a._model_picker_state["chat:777"] = _picker_state(
            owner_user_id="", provider_msg_id="mid-live", providers=self._providers(),
        )

        # A stranger taps an old message's button: refused, and nothing is bound.
        await a._on_callback(_callback("model:provider:deepseek", user_id=99, mid="mid-old", chat_id=777))
        assert a._model_picker_state["chat:777"]["owner_user_id"] == ""

        # Neither user's tap can claim an unowned session.
        await a._on_callback(_callback("model:provider:deepseek", user_id=42, mid="mid-live", chat_id=777))
        assert a._model_picker_state["chat:777"]["owner_user_id"] == ""
        a._http_client.post.assert_not_called()

    # ── TTL ──────────────────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_expired_session_is_ignored_and_pruned(self):
        a = self._make_adapter()
        a._model_picker_state["chat:777"] = _picker_state(
            owner_user_id="42", provider_msg_id="mid-live", providers=self._providers(),
            updated_at=time.monotonic() - adapter.MODEL_PICKER_TTL_SECONDS - 1,
        )

        await a._on_callback(_callback("model:provider:deepseek", user_id=42, mid="mid-live", chat_id=777))
        a._http_client.post.assert_not_called()
        assert a._model_picker_state == {}  # expired entry dropped

    @pytest.mark.asyncio
    async def test_accepted_tap_refreshes_ttl(self):
        a = self._make_adapter()
        stale_at = time.monotonic() - adapter.MODEL_PICKER_TTL_SECONDS + 30  # still inside the TTL
        a._model_picker_state["user:42"] = _picker_state(
            owner_user_id="42", provider_msg_id="mid-001", providers=self._providers(),
            updated_at=stale_at,
        )

        await a._on_callback(_callback("model:provider:deepseek", user_id=42, mid="mid-001"))
        a._http_client.put.assert_called_once()
        assert a._model_picker_state["user:42"]["updated_at"] > stale_at

    @pytest.mark.asyncio
    async def test_replayed_pick_is_ignored(self):
        """A re-tapped pick button cannot switch the model twice."""
        a = self._make_adapter()
        calls = []

        async def on_selected(chat_id, model_id, provider_slug):
            calls.append(model_id)
            return "switched"

        a._model_picker_state["user:42"] = _picker_state(
            owner_user_id="42", provider_msg_id="mid-provider", model_msg_id="mid-models",
            providers=self._providers(), on_model_selected=on_selected,
        )

        await a._on_callback(_callback("model:pick:deepseek-v3:deepseek", user_id=42, mid="mid-models"))
        await a._on_callback(_callback("model:pick:deepseek-v3:deepseek", user_id=42, mid="mid-models"))

        assert calls == ["deepseek-v3"]
        a.send.assert_called_once()

    @pytest.mark.asyncio
    async def test_tap_without_session_is_inert(self):
        a = self._make_adapter()
        await a._on_callback(_callback("model:pick:deepseek-v3:deepseek", user_id=42, mid="mid-any"))
        a.send.assert_not_called()
        a._http_client.post.assert_not_called()
        assert a._model_picker_state == {}

    # ── payload plumbing ─────────────────────────────────────────────────

    def test_owner_derivation(self):
        a = self._make_adapter()
        assert a._model_picker_owner("user:42", None) == "42"
        assert a._model_picker_owner("chat:777", None) == ""
        assert a._model_picker_owner("chat:777", {"user_id": 7}) == "7"
        assert a._model_picker_owner("user:42", {"owner_user_id": 9}) == "9"
        a._remember_interaction_owner(session_key="s42", chat_id="chat:777", user_id="42")
        assert a._model_picker_owner("chat:777", None, "s42") == "42"
        assert a._model_picker_owner("chat:777", None, "other") == ""


class TestRecentModelsPicker:
    """RMD-001–004: recent models top quick-pick block in /model."""

    def _make_adapter(self, tmp_path):
        from gateway.config import PlatformConfig
        cfg = PlatformConfig(
            enabled=True,
            token="test-token",
            extra={"token": "test-token", "allowed_users": ["42", "99"], "group_policy": "open"},
        )
        a = adapter.MaxAdapter(cfg)
        a._recent_models_path = tmp_path / "max_recent_models.json"
        a._http_client = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"message": {"body": {"mid": "mid-picker"}}}
        a._http_client.post = AsyncMock(return_value=mock_resp)
        a._http_client.put = AsyncMock(
            return_value=MagicMock(status_code=200, json=MagicMock(return_value={"success": True}))
        )
        a.send = AsyncMock()
        a.delete_message = AsyncMock(return_value=MagicMock(success=True))
        return a

    @staticmethod
    def _providers():
        return [
            {
                "slug": "openrouter",
                "name": "OpenRouter",
                "models": ["gpt-4", "claude-3", "deepseek-r1"],
                "is_current": True,
            },
            {
                "slug": "deepseek",
                "name": "DeepSeek",
                "models": ["deepseek-v3", "deepseek-chat"],
                "is_current": False,
            },
            {
                "slug": "ollama",
                "name": "Ollama",
                "models": ["qwen2.5:7b"],
                "is_current": False,
            },
        ]

    @pytest.mark.asyncio
    async def test_recent_models_recorded_deduped_capped_and_rendered(self, tmp_path):
        import json

        a = self._make_adapter(tmp_path)
        providers = self._providers()

        async def on_selected(chat_id, model_id, provider_slug):
            return f"Switched to {model_id}"

        picks = [
            ("openrouter", "gpt-4"),
            ("deepseek", "deepseek-v3"),
            ("openrouter", "claude-3"),
            ("deepseek", "deepseek-chat"),
            ("ollama", "qwen2.5:7b"),
            ("deepseek", "deepseek-v3"),  # duplicate promoted to front
        ]
        for idx, (prov, mod) in enumerate(picks):
            a._model_picker_state["user:42"] = _picker_state(
                provider_msg_id=f"mid-{idx}",
                model_msg_id=f"mid-m-{idx}",
                providers=providers,
                on_model_selected=on_selected,
            )
            await a._on_callback(_callback(f"model:pick:{mod}:{prov}", user_id=42, mid=f"mid-m-{idx}"))

        saved = json.loads(a._recent_models_path.read_text(encoding="utf-8"))
        assert saved == [
            {"provider": "deepseek", "model": "deepseek-v3"},
            {"provider": "ollama", "model": "qwen2.5:7b"},
            {"provider": "deepseek", "model": "deepseek-chat"},
            {"provider": "openrouter", "model": "claude-3"},
        ]

        # send_model_picker shows active one with ✅ and others with ⭐ at top (1 per row)
        await a.send_model_picker(
            chat_id="user:42",
            providers=providers,
            current_model="deepseek-v3",
            current_provider="deepseek",
            session_key="s",
            on_model_selected=on_selected,
        )
        body = a._http_client.post.call_args[1]["json"]
        buttons = body["attachments"][0]["payload"]["buttons"]
        assert buttons[0] == [{"type": "callback", "text": "✅ deepseek-v3", "payload": "model:pick:deepseek-v3:deepseek"}]
        assert buttons[1] == [{"type": "callback", "text": "⭐ qwen2.5:7b", "payload": "model:pick:qwen2.5:7b:ollama"}]
        assert buttons[2] == [{"type": "callback", "text": "⭐ deepseek-chat", "payload": "model:pick:deepseek-chat:deepseek"}]
        assert buttons[3] == [{"type": "callback", "text": "⭐ claude-3", "payload": "model:pick:claude-3:openrouter"}]
        # Followed by 2-column provider buttons and Cancel
        assert [b["payload"] for b in buttons[4]] == ["model:provider:openrouter", "model:provider:deepseek"]
        assert [b["payload"] for b in buttons[5]] == ["model:provider:ollama"]
        assert buttons[6] == [{"type": "callback", "text": "🔴 Cancel", "payload": "model:cancel"}]

        # _on_model_back also renders recent block at the top
        a._model_picker_state["user:42"]["model_msg_id"] = "mid-models"
        await a._on_callback(_callback("model:back", user_id=42, mid="mid-models"))
        put_body = a._http_client.put.call_args[1]["json"]
        back_buttons = put_body["attachments"][0]["payload"]["buttons"]
        assert back_buttons[:4] == buttons[:4]

    @pytest.mark.asyncio
    async def test_stale_recent_models_filtered_out(self, tmp_path):
        import json

        a = self._make_adapter(tmp_path)
        a._recent_models_path.write_text(
            json.dumps([
                {"provider": "removed-provider", "model": "ghost"},
                {"provider": "openrouter", "model": "deleted-model"},
                {"provider": "deepseek", "model": "deepseek-v3"},
            ]),
            encoding="utf-8",
        )
        await a.send_model_picker(
            chat_id="user:42",
            providers=self._providers(),
            current_model="gpt-4",
            current_provider="openrouter",
            session_key="s",
            on_model_selected=AsyncMock(return_value="ok"),
        )
        buttons = a._http_client.post.call_args[1]["json"]["attachments"][0]["payload"]["buttons"]
        recent_rows = [row for row in buttons if row[0]["payload"].startswith("model:pick:")]
        assert len(recent_rows) == 1
        assert recent_rows[0][0]["payload"] == "model:pick:deepseek-v3:deepseek"

    @pytest.mark.asyncio
    async def test_one_tap_pick_from_first_screen_and_owner_safety(self, tmp_path):
        import json

        a = self._make_adapter(tmp_path)
        a._recent_models_path.write_text(
            json.dumps([{"provider": "ollama", "model": "qwen2.5:7b"}]),
            encoding="utf-8",
        )
        calls = []

        async def on_selected(chat_id, model_id, provider_slug):
            calls.append((chat_id, model_id, provider_slug))
            return f"Switched to {model_id}"

        await a.send_model_picker(
            chat_id="chat:777",
            providers=self._providers(),
            current_model="gpt-4",
            current_provider="openrouter",
            session_key="s",
            on_model_selected=on_selected,
            metadata={"user_id": 42},
        )
        # Foreign user rejected
        await a._on_callback(
            _callback("model:pick:qwen2.5:7b:ollama", user_id=99, mid="mid-picker", chat_id=777)
        )
        assert calls == []
        # Stale message_id rejected
        await a._on_callback(
            _callback("model:pick:qwen2.5:7b:ollama", user_id=42, mid="mid-old", chat_id=777)
        )
        assert calls == []
        # Owner with matching message_id succeeds in 1 tap
        await a._on_callback(
            _callback("model:pick:qwen2.5:7b:ollama", user_id=42, mid="mid-picker", chat_id=777)
        )
        assert calls == [("chat:777", "qwen2.5:7b", "ollama")]
        assert "chat:777" not in a._model_picker_state

    @pytest.mark.asyncio
    async def test_corrupt_or_unwritable_recent_models_degrades_gracefully(self, tmp_path, monkeypatch):
        a = self._make_adapter(tmp_path)
        a._recent_models_path.write_text("{not valid json", encoding="utf-8")

        async def on_selected(chat_id, model_id, provider_slug):
            return "ok"

        res = await a.send_model_picker(
            chat_id="user:42",
            providers=self._providers(),
            current_model="gpt-4",
            current_provider="openrouter",
            session_key="s",
            on_model_selected=on_selected,
        )
        assert res.success is True
        buttons = a._http_client.post.call_args[1]["json"]["attachments"][0]["payload"]["buttons"]
        assert not any(b["payload"].startswith("model:pick:") for row in buttons for b in row)

        # Unwritable filesystem during save never raises
        def _boom(*args, **kwargs):
            raise OSError("read-only fs")

        monkeypatch.setattr(type(a._recent_models_path), "write_text", _boom)
        await a._on_callback(_callback("model:pick:deepseek-v3:deepseek", user_id=42, mid="mid-picker"))
        a.send.assert_called_once()
        assert a.send.call_args[0][1] == "ok"
