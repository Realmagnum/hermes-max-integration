"""Tests for per-chat session status panel (SP-001 .. SP-005)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from gateway.config import PlatformConfig

import adapter

STATUS_PANEL_REPOST_THRESHOLD = 8


def _make_adapter(
    tmp_path: Path,
    *,
    extra: dict | None = None,
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> adapter.MaxAdapter:
    if monkeypatch is not None:
        for var in (
            "MAX_STATUS_PANEL",
            "MAX_STATUS_PANEL_INTERVAL",
            "MAX_STATUS_PANEL_DM_MODE",
            "MAX_STATUS_PANEL_AUTO_CREATE",
        ):
            monkeypatch.delenv(var, raising=False)
    base_extra = {
        "token": "test-token",
        "allowed_users": ["42", "99"],
        "group_policy": "open",
        "group_allow_admin_from": ["42"],
        "status_panel": True,
        "status_panel_interval": 60,
        "status_panel_dm_mode": "anchor",
        "status_panel_auto_create": True,
    }
    if extra:
        base_extra.update(extra)
    cfg = PlatformConfig(enabled=True, token="test-token", extra=base_extra)
    a = adapter.MaxAdapter(cfg)
    a._status_panel_state_file = tmp_path / "max_status_panels.json"
    a._status_panels = {}
    a._load_status_panels()

    a._http_client = AsyncMock()
    post_resp = MagicMock()
    post_resp.status_code = 200
    post_resp.raise_for_status = MagicMock()
    post_resp.json.return_value = {"message": {"body": {"mid": "mid-panel-1"}}}
    a._http_client.post = AsyncMock(return_value=post_resp)

    put_resp = MagicMock()
    put_resp.status_code = 200
    put_resp.raise_for_status = MagicMock()
    put_resp.json.return_value = {"success": True}
    a._http_client.put = AsyncMock(return_value=put_resp)

    del_resp = MagicMock()
    del_resp.status_code = 200
    del_resp.raise_for_status = MagicMock()
    del_resp.json.return_value = {"success": True}
    a._http_client.delete = AsyncMock(return_value=del_resp)

    a._collect_status_panel_snapshot = MagicMock(return_value={
        "session_id": "sess1234567890",
        "title": "CI Setup",
        "status": "idle",
        "model": "claude-sonnet-4",
        "provider": "anthropic",
        "reasoning_effort": "medium",
        "show_reasoning": False,
        "approval_mode": "manual",
        "yolo": False,
        "context_used": 64_000,
        "context_total": 200_000,
        "message_count": 18,
        "total_tokens": 90_000,
    })
    return a


def _cb_update(
    payload: str,
    *,
    user_id: int = 42,
    mid: str = "mid-panel-1",
    chat_id: int | None = None,
    chat_type: str = "dialog",
) -> dict:
    recipient: dict = {"chat_type": chat_type}
    if chat_id is not None:
        recipient["chat_id"] = chat_id
    return {
        "update_type": "message_callback",
        "callback": {"payload": payload, "user": {"user_id": user_id}},
        "message": {
            "recipient": recipient,
            "body": {"mid": mid},
        },
    }


class TestStatusPanelConfig:
    """SP-001: config defaults, validation, and YAML mapping."""

    def test_defaults_when_unconfigured(self, monkeypatch):
        for var in (
            "MAX_STATUS_PANEL",
            "MAX_STATUS_PANEL_INTERVAL",
            "MAX_STATUS_PANEL_DM_MODE",
            "MAX_STATUS_PANEL_AUTO_CREATE",
        ):
            monkeypatch.delenv(var, raising=False)
        cfg = PlatformConfig(enabled=True, token="t", extra={"token": "t"})
        a = adapter.MaxAdapter(cfg)
        assert a._status_panel_enabled is True
        assert a._status_panel_interval == 60
        assert a._status_panel_dm_mode == "anchor"
        assert a._status_panel_auto_create is True

    def test_opt_out_via_env_and_extra(self, monkeypatch):
        monkeypatch.setenv("MAX_STATUS_PANEL", "false")
        cfg_env = PlatformConfig(enabled=True, token="t", extra={"token": "t", "status_panel": True})
        a_env = adapter.MaxAdapter(cfg_env)
        assert a_env._status_panel_enabled is False
        assert a_env._status_panel_allowed_for_chat("user:42") is False

        monkeypatch.delenv("MAX_STATUS_PANEL", raising=False)
        cfg_extra = PlatformConfig(enabled=True, token="t", extra={"token": "t", "status_panel": False})
        a_extra = adapter.MaxAdapter(cfg_extra)
        assert a_extra._status_panel_enabled is False
        assert a_extra._status_panel_allowed_for_chat("user:42") is False

    def test_invalid_values_fall_back_safely(self, monkeypatch):
        monkeypatch.setenv("MAX_STATUS_PANEL", "true")
        monkeypatch.setenv("MAX_STATUS_PANEL_INTERVAL", "3")  # below min 10
        monkeypatch.setenv("MAX_STATUS_PANEL_DM_MODE", "invalid-mode")
        monkeypatch.setenv("MAX_STATUS_PANEL_AUTO_CREATE", "false")
        cfg = PlatformConfig(enabled=True, token="t", extra={"token": "t"})
        a = adapter.MaxAdapter(cfg)
        assert a._status_panel_enabled is True
        assert a._status_panel_interval == 60
        assert a._status_panel_dm_mode == "anchor"
        assert a._status_panel_auto_create is False

    def test_zero_interval_disables_periodic_polling(self, monkeypatch):
        monkeypatch.setenv("MAX_STATUS_PANEL", "true")
        monkeypatch.setenv("MAX_STATUS_PANEL_INTERVAL", "0")
        cfg = PlatformConfig(enabled=True, token="t", extra={"token": "t"})
        a = adapter.MaxAdapter(cfg)
        assert a._status_panel_interval == 0

    def test_apply_yaml_config_maps_status_panel_keys(self):
        extra = adapter._apply_yaml_config(
            {},
            {
                "status_panel": True,
                "status_panel_interval": 120,
                "status_panel_dm_mode": "repost",
                "status_panel_auto_create": False,
            },
        )
        assert extra == {
            "status_panel": True,
            "status_panel_interval": 120,
            "status_panel_dm_mode": "repost",
            "status_panel_auto_create": False,
        }


class TestStatusPanelLifecycle:
    """SP-002 & SP-003: creation, pinning, DM modes, dedup, and persistence."""

    @pytest.mark.asyncio
    async def test_group_panel_creates_pins_and_persists(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        # Real group snapshots carry no per-member session facts (is_group=True).
        a._collect_status_panel_snapshot.return_value.update({
            "is_group": True,
            "session_id": "",
            "title": "",
            "context_used": 0,
            "context_total": 0,
            "message_count": 0,
        })
        ok = await a.ensure_status_panel("chat:-100", explicit=True)
        assert ok is True

        # Posted interactive card with 5 buttons
        assert a._http_client.post.await_count == 1
        post_json = a._http_client.post.await_args.kwargs["json"]
        assert "**Чат** · группа" in post_json["text"]
        assert "Сессия" not in post_json["text"]
        assert "Контекст" not in post_json["text"]
        assert "claude-sonnet-4" in post_json["text"]
        assert "medium" in post_json["text"]
        assert "manual" in post_json["text"]
        buttons = post_json["attachments"][0]["payload"]["buttons"]
        payloads = [btn["payload"] for row in buttons for btn in row]
        assert payloads == [
            "panel:refresh",
            "panel:model",
            "panel:reasoning",
            "panel:approval",
            "panel:sessions",
        ]

        # Pinned in group chat with notify=False
        assert a._http_client.put.await_count == 1
        pin_url = a._http_client.put.await_args.args[0]
        assert pin_url.endswith("/chats/-100/pin")
        assert a._http_client.put.await_args.kwargs["json"] == {
            "message_id": "mid-panel-1",
            "notify": False,
        }

        # State persisted and reloaded on restart
        saved = json.loads((tmp_path / "max_status_panels.json").read_text(encoding="utf-8"))
        assert saved["chat:-100"]["message_id"] == "mid-panel-1"
        assert saved["chat:-100"]["pinned"] is True

        # Unchanged snapshot skips edit
        a._http_client.put.reset_mock()
        ok2 = await a.ensure_status_panel("chat:-100", force=False)
        assert ok2 is True
        assert a._http_client.put.await_count == 0

        # Changed snapshot edits existing message in place
        a._collect_status_panel_snapshot.return_value["model"] = "gpt-5"
        ok3 = await a.ensure_status_panel("chat:-100", force=False)
        assert ok3 is True
        assert a._http_client.put.await_count == 1
        assert a._http_client.put.await_args.kwargs["params"] == {"message_id": "mid-panel-1"}

    @pytest.mark.asyncio
    async def test_group_pin_403_degrades_gracefully(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        pin_resp = MagicMock()
        pin_resp.status_code = 403
        a._http_client.put = AsyncMock(return_value=pin_resp)

        ok = await a.ensure_status_panel("chat:-200", explicit=True)
        assert ok is True
        assert a._status_panels["chat:-200"]["message_id"] == "mid-panel-1"
        assert a._status_panels["chat:-200"]["pinned"] is False

    @pytest.mark.asyncio
    async def test_dm_anchor_and_repost_and_off_modes(self, tmp_path, monkeypatch):
        # anchor mode: posts without pin, edits in place
        a = _make_adapter(tmp_path, extra={"status_panel_dm_mode": "anchor"}, monkeypatch=monkeypatch)
        ok = await a.ensure_status_panel("user:42")
        assert ok is True
        assert a._http_client.post.await_count == 1
        assert a._http_client.put.await_count == 0  # no pin call in DM
        assert a._status_panels["user:42"]["pinned"] is False

        # repost mode: deletes & reposts once messages_since_panel hits threshold
        a._status_panel_dm_mode = "repost"
        a._status_panels["user:42"]["messages_since_panel"] = STATUS_PANEL_REPOST_THRESHOLD
        resp2 = MagicMock()
        resp2.status_code = 200
        resp2.raise_for_status = MagicMock()
        resp2.json.return_value = {"message": {"body": {"mid": "mid-panel-2"}}}
        a._http_client.post = AsyncMock(return_value=resp2)

        ok2 = await a.ensure_status_panel("user:42")
        assert ok2 is True
        assert a._http_client.delete.await_count == 1
        assert a._status_panels["user:42"]["message_id"] == "mid-panel-2"
        assert a._status_panels["user:42"]["messages_since_panel"] == 0

        # off mode: skips DM automatically
        b = _make_adapter(tmp_path, extra={"status_panel_dm_mode": "off"}, monkeypatch=monkeypatch)
        assert await b.ensure_status_panel("user:99") is False
        assert b._http_client.post.await_count == 0

    @pytest.mark.asyncio
    async def test_per_chat_isolation(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        mids = iter(["mid-dm", "mid-grp"])

        def _post_side_effect(*_args, **_kwargs):
            r = MagicMock()
            r.status_code = 200
            r.raise_for_status = MagicMock()
            r.json.return_value = {"message": {"body": {"mid": next(mids)}}}
            return r

        a._http_client.post = AsyncMock(side_effect=_post_side_effect)
        assert await a.ensure_status_panel("user:42") is True
        assert await a.ensure_status_panel("chat:-555", explicit=True) is True
        assert a._status_panels["user:42"]["message_id"] == "mid-dm"
        assert a._status_panels["chat:-555"]["message_id"] == "mid-grp"

    @pytest.mark.asyncio
    async def test_failed_edit_recreates_panel(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        await a.ensure_status_panel("chat:-300", explicit=True)
        assert a._status_panels["chat:-300"]["message_id"] == "mid-panel-1"

        # Simulate deleted message on edit -> recreate -> pin new message
        edit_fail = MagicMock()
        edit_fail.status_code = 404
        edit_fail.raise_for_status.side_effect = RuntimeError("404 Not Found")
        pin_ok = MagicMock()
        pin_ok.status_code = 200
        a._http_client.put = AsyncMock(side_effect=[edit_fail, pin_ok])

        post_new = MagicMock()
        post_new.status_code = 200
        post_new.raise_for_status = MagicMock()
        post_new.json.return_value = {"message": {"body": {"mid": "mid-panel-recreated"}}}
        a._http_client.post = AsyncMock(return_value=post_new)

        ok = await a.ensure_status_panel("chat:-300", force=True)
        assert ok is True
        assert a._status_panels["chat:-300"]["message_id"] == "mid-panel-recreated"


class TestStatusPanelCallbacksAndCommands:
    """SP-004 & SP-005: quick actions, separate pickers, security, and /panel."""

    @pytest.mark.asyncio
    async def test_refresh_model_reasoning_sessions_callbacks(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        await a.ensure_status_panel("user:42")
        a._http_client.put.reset_mock()

        # Refresh forces edit in place; second immediate tap is throttled
        ev_r1 = await a._on_callback(_cb_update("panel:refresh", user_id=42, mid="mid-panel-1"))
        assert ev_r1 is None
        assert a._http_client.put.await_count == 1
        ev_r2 = await a._on_callback(_cb_update("panel:refresh", user_id=42, mid="mid-panel-1"))
        assert ev_r2 is None
        assert a._http_client.put.await_count == 1

        # Model -> dispatches /model without editing panel
        ev_m = await a._on_callback(_cb_update("panel:model", user_id=42, mid="mid-panel-1"))
        assert ev_m is not None
        assert ev_m.text == "/model"

        # Reasoning -> dispatches /reasoning
        ev_re = await a._on_callback(_cb_update("panel:reasoning", user_id=42, mid="mid-panel-1"))
        assert ev_re is not None
        assert ev_re.text == "/reasoning"

        # Sessions (cross_session off) -> dispatches /sessions
        ev_s = await a._on_callback(_cb_update("panel:sessions", user_id=42, mid="mid-panel-1"))
        assert ev_s is not None
        assert ev_s.text == "/sessions"

    @pytest.mark.asyncio
    async def test_approval_picker_is_separate_and_owner_bound(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        await a.ensure_status_panel("chat:-777", explicit=True)

        picker_resp = MagicMock()
        picker_resp.status_code = 200
        picker_resp.raise_for_status = MagicMock()
        picker_resp.json.return_value = {"message": {"body": {"mid": "mid-appr-picker"}}}
        a._http_client.post = AsyncMock(return_value=picker_resp)

        ev = await a._on_callback(
            _cb_update("panel:approval", user_id=42, mid="mid-panel-1", chat_id=-777, chat_type="chat")
        )
        assert ev is None
        assert len(a._panel_approval_pickers) == 1
        interaction_id = next(iter(a._panel_approval_pickers))

        # Foreign user cannot consume owner's approval picker
        ev_foreign = await a._on_callback(
            _cb_update(
                f"panel_appr:{interaction_id}:mode:smart",
                user_id=99,
                mid="mid-appr-picker",
                chat_id=-777,
                chat_type="chat",
            )
        )
        assert ev_foreign is None
        assert interaction_id in a._panel_approval_pickers

        # Owner selects smart -> deletes picker and dispatches /approvals smart
        ev_owner = await a._on_callback(
            _cb_update(
                f"panel_appr:{interaction_id}:mode:smart",
                user_id=42,
                mid="mid-appr-picker",
                chat_id=-777,
                chat_type="chat",
            )
        )
        assert ev_owner is not None
        assert ev_owner.text == "/approvals smart"
        assert interaction_id not in a._panel_approval_pickers
        assert a._http_client.delete.await_count == 1

    @pytest.mark.asyncio
    async def test_forged_message_id_rejected_fail_closed(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        await a.ensure_status_panel("user:42")
        ev = await a._on_callback(_cb_update("panel:model", user_id=42, mid="mid-forged"))
        assert ev is None

    @pytest.mark.asyncio
    async def test_panel_command_on_off_repin_and_bot_commands(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, extra={"status_panel": False}, monkeypatch=monkeypatch)
        a.send = AsyncMock()

        # /panel on explicitly enables panel for this chat and answers visibly
        await a._handle_panel_command("/panel on", "user:42", "42")
        assert a._status_panels["user:42"]["enabled"] is True
        assert a._status_panels["user:42"]["message_id"] == "mid-panel-1"
        a.send.assert_awaited_once_with(
            "user:42", "🔄 Панель статуса обновлена.", voice_after_text=False
        )

        # /panel refresh also confirms (editing a MAX message is silent)
        a.send.reset_mock()
        await a._handle_panel_command("/panel", "user:42", "42")
        a.send.assert_awaited_once_with(
            "user:42", "🔄 Панель статуса обновлена.", voice_after_text=False
        )

        # /panel off disables and deletes panel
        await a._handle_panel_command("/panel off", "user:42", "42")
        assert a._status_panels["user:42"]["enabled"] is False
        assert a._http_client.delete.await_count == 1

        # /panel is registered in _set_bot_commands
        patch_resp = MagicMock()
        patch_resp.status_code = 200
        a._http_client.patch = AsyncMock(return_value=patch_resp)
        assert await a._set_bot_commands() is True
        cmds = a._http_client.patch.await_args.kwargs["json"]["commands"]
        assert any(c["name"] == "panel" for c in cmds)

    @pytest.mark.asyncio
    async def test_group_panel_is_not_auto_created_and_on_command_replies(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        a.send = AsyncMock()
        a._collect_status_panel_snapshot.return_value.update({
            "is_group": True,
            "session_id": "",
            "title": "",
            "context_used": 0,
            "context_total": 0,
            "message_count": 0,
        })

        # Group cards never appear implicitly (no session facts to show)
        assert a._status_panel_allowed_for_chat("chat:-900") is False
        assert await a.ensure_status_panel("chat:-900") is False
        assert a._http_client.post.await_count == 0
        a._schedule_status_panel_refresh("chat:-900")
        assert a._status_panel_refresh_tasks == {}

        # Explicit /panel on posts the chat card and confirms visibly
        await a._handle_panel_command("/panel on", "chat:-900", "42")
        assert a._http_client.post.await_count == 1
        text = a._http_client.post.await_args.kwargs["json"]["text"]
        assert "**Чат** · группа" in text
        assert "Контекст" not in text
        a.send.assert_awaited_once_with(
            "chat:-900",
            "🔄 Панель статуса обновлена (сообщение закреплено в чате).",
            voice_after_text=False,
        )

        # Once enabled, the group card keeps refreshing normally
        assert a._status_panel_allowed_for_chat("chat:-900") is True

        # Without a successful pin the confirmation does not claim pinning
        a.send.reset_mock()
        pin_resp = MagicMock()
        pin_resp.status_code = 403
        a._http_client.put = AsyncMock(return_value=pin_resp)
        await a._handle_panel_command("/panel on", "chat:-901", "42")
        a.send.assert_awaited_once_with(
            "chat:-901",
            "🔄 Панель статуса обновлена (сообщение в чате, без закрепления).",
            voice_after_text=False,
        )

    @pytest.mark.asyncio
    async def test_repost_preserves_old_panel_when_post_fails(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        await a.ensure_status_panel("user:42")
        assert a._status_panels["user:42"]["message_id"] == "mid-panel-1"

        fail_res = MagicMock(success=False, message_id=None)
        a._post_interactive = AsyncMock(return_value=fail_res)
        a.delete_message = AsyncMock()
        ok = await a.ensure_status_panel("user:42", force=True, repin=True)
        assert ok is False
        a.delete_message.assert_not_awaited()
        assert a._status_panels["user:42"]["message_id"] == "mid-panel-1"

    @pytest.mark.asyncio
    async def test_pin_chat_message_soft_error_returns_false(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        soft_err = MagicMock()
        soft_err.status_code = 200
        soft_err.json.return_value = {"code": "attachment.denied", "message": "forbidden"}
        a._http_client.put = AsyncMock(return_value=soft_err)
        assert await a._pin_chat_message("user:42", "mid-1") is False

    def test_prune_expired_approval_pickers_and_cap(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        a._panel_approval_pickers["expired"] = {"expires_at": 1.0}
        for i in range(260):
            a._panel_approval_pickers[f"k{i}"] = {"expires_at": 10**12}
        a._prune_expired_approval_pickers(now=100.0)
        assert "expired" not in a._panel_approval_pickers
        assert len(a._panel_approval_pickers) == 255

    @pytest.mark.asyncio
    async def test_group_panel_admin_guard_blocks_non_owner(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        a._cross_session_users = {"99"}
        a.send = AsyncMock()
        await a.ensure_status_panel("chat:100", explicit=True)

        await a._handle_panel_command("/panel off", "chat:100", "99")
        assert a._status_panels["chat:100"]["enabled"] is True
        a.send.assert_awaited()

        ev = await a._on_callback(_cb_update("panel:approval", user_id=99, chat_id=100, chat_type="chat", mid="mid-panel-1"))
        assert ev is None

class TestStatusPanelCoreIntegration:
    """Real snapshot collection (state.db + sessions.json + config.yaml), choice picker, and instant refresh."""

    def test_real_snapshot_reads_state_db_and_platform_show_reasoning(self, tmp_path, monkeypatch):
        cfg = PlatformConfig(enabled=True, token="t", extra={"token": "t", "allowed_users": ["42"]})
        a = adapter.MaxAdapter(cfg)
        hermes_home = tmp_path / "hermes_home"
        hermes_home.mkdir()
        (hermes_home / "config.yaml").write_text(
            "model:\n"
            "  default: claude-sonnet-4\n"
            "  provider: anthropic\n"
            "  context_length: 200000\n"
            "agent:\n"
            "  reasoning_effort: low\n"
            "display:\n"
            "  show_reasoning: false\n"
            "  platforms:\n"
            "    max:\n"
            "      show_reasoning: true\n"
            "approvals:\n"
            "  mode: smart\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(a, "_panel_hermes_home", lambda: hermes_home)

        routing_entry = json.dumps({
            "session_id": "sess-db-999",
            "display_name": "DB Session",
            "origin": {"platform": "max", "chat_id": "user:42"},
            "model_override": {"model": "gpt-5", "provider": "openai"},
            "yolo": True,
            "last_prompt_tokens": 50000,
            "total_tokens": 75000,
        })

        class _FakeDB:
            def load_gateway_routing_entries(self):
                return {"max:dm:42": routing_entry}

            def get_session(self, sid):
                assert sid == "sess-db-999"
                return {"title": "DB Title", "message_count": 12}

            def close(self):
                return None

        import hermes_state
        monkeypatch.setattr(hermes_state, "SessionDB", _FakeDB)

        snap = a._collect_status_panel_snapshot("user:42")
        assert snap["session_id"] == "sess-db-999"
        assert snap["title"] == "DB Title"
        assert snap["model"] == "gpt-5"
        assert snap["provider"] == "openai"
        assert snap["reasoning_effort"] == "low"
        assert snap["show_reasoning"] is True
        assert snap["approval_mode"] == "smart"
        assert snap["yolo"] is True
        assert snap["context_used"] == 50000
        assert snap["context_total"] == 200000
        assert snap["message_count"] == 12

        # Per-chat reasoning override takes precedence and clears on reset
        a._note_panel_reasoning_selection("user:42", "high")
        assert a._collect_status_panel_snapshot("user:42")["reasoning_effort"] == "high"
        a._note_panel_reasoning_selection("user:42", "reset")
        assert a._collect_status_panel_snapshot("user:42")["reasoning_effort"] == "low"

    def test_real_snapshot_falls_back_to_sessions_json(self, tmp_path, monkeypatch):
        cfg = PlatformConfig(enabled=True, token="t", extra={"token": "t"})
        a = adapter.MaxAdapter(cfg)
        hermes_home = tmp_path / "hermes_home"
        (hermes_home / "sessions").mkdir(parents=True)
        (hermes_home / "sessions" / "sessions.json").write_text(
            json.dumps({
                "_README": "metadata",
                "max:dm:42": {
                    "session_id": "sess-json-1",
                    "display_name": "JSON Session",
                    "origin": {"platform": "max", "chat_id": "user:42"},
                    "last_prompt_tokens": 1200,
                },
            }),
            encoding="utf-8",
        )
        monkeypatch.setattr(a, "_panel_hermes_home", lambda: hermes_home)

        class _EmptyDB:
            def load_gateway_routing_entries(self):
                return {}

            def get_session(self, _sid):
                return None

            def close(self):
                return None

        import hermes_state
        monkeypatch.setattr(hermes_state, "SessionDB", _EmptyDB)

        snap = a._collect_status_panel_snapshot("user:42")
        assert snap["session_id"] == "sess-json-1"
        assert snap["title"] == "JSON Session"
        assert snap["context_used"] == 1200

    @pytest.mark.asyncio
    async def test_send_choice_picker_and_callback_security(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        a.send = AsyncMock()
        a._schedule_status_panel_refresh = MagicMock()
        a._remember_interaction_owner(session_key="max:grp:-100", chat_id="chat:-100", user_id="42")

        picker_resp = MagicMock()
        picker_resp.status_code = 200
        picker_resp.raise_for_status = MagicMock()
        picker_resp.json.return_value = {"message": {"body": {"mid": "mid-choice-1"}}}
        a._http_client.post = AsyncMock(return_value=picker_resp)

        chosen: list[tuple[str, str]] = []

        async def _on_choice(cid: str, val: str) -> str:
            chosen.append((cid, val))
            return f"Reasoning set to {val}"

        res = await a.send_choice_picker(
            chat_id="chat:-100",
            title="Select reasoning effort",
            choices=[
                {"value": "low", "label": "low", "is_current": False},
                {"value": "high", "label": "high", "is_current": True},
            ],
            session_key="max:grp:-100",
            on_choice_selected=_on_choice,
        )
        assert res.success is True
        assert len(a._choice_pickers) == 1
        iid = next(iter(a._choice_pickers))

        # Foreign user cannot consume owner's choice picker
        await a._on_callback(
            _cb_update(f"choice:{iid}:0", user_id=99, mid="mid-choice-1", chat_id=-100, chat_type="chat")
        )
        assert iid in a._choice_pickers
        assert chosen == []

        # Forged message_id rejected
        await a._on_callback(
            _cb_update(f"choice:{iid}:0", user_id=42, mid="mid-forged", chat_id=-100, chat_type="chat")
        )
        assert iid in a._choice_pickers

        # Owner picks index 0 ("low") -> deletes picker, calls callback, updates override, schedules refresh
        await a._on_callback(
            _cb_update(f"choice:{iid}:0", user_id=42, mid="mid-choice-1", chat_id=-100, chat_type="chat")
        )
        assert iid not in a._choice_pickers
        assert chosen == [("chat:-100", "low")]
        assert a._panel_reasoning_overrides.get("chat:-100") == "low"
        a.send.assert_awaited_once_with("chat:-100", "Reasoning set to low")
        a._schedule_status_panel_refresh.assert_called_once_with("chat:-100", delay=0.5, force=True)

    @pytest.mark.asyncio
    async def test_model_picked_and_session_picked_trigger_instant_refresh(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        a.send = AsyncMock()
        a.delete_message = AsyncMock()
        a._schedule_status_panel_refresh = MagicMock()

        # Model picked
        a._model_picker_state["user:42"] = {
            "owner_user_id": "42",
            "model_msg_id": "mid-m1",
            "on_model_selected": AsyncMock(return_value="Model switched"),
        }
        await a._on_model_picked("user:42", "gpt-5", "openai", "42")
        a._schedule_status_panel_refresh.assert_called_with("user:42", delay=0.5, force=True)

        # Session picked
        import asyncio

        monkeypatch.setattr(a, "register_post_delivery_callback", lambda _sk, cb: asyncio.create_task(cb()), raising=False)
        a._cross_session = True
        a._cross_session_users = {"42"}
        a._schedule_status_panel_refresh.reset_mock()
        a._panel_reasoning_overrides["user:42"] = "high"
        record = a._register_interaction(
            "session", "s1", owner_user_id="42", chat_id="user:42", message_id="mid-s1", ttl=100.0,
        )
        record["rows"] = [{"id": "sess-2", "source": "max", "title": "Next"}]
        a._session_picker_state["s1"] = record
        await a._handle_session_callback("session:s1:pick:1", user_id="42", scoped_chat="user:42", message_id="mid-s1")
        await asyncio.sleep(0)
        assert "user:42" not in a._panel_reasoning_overrides
        a._schedule_status_panel_refresh.assert_called_with("user:42", delay=0.5, force=True)

    def test_group_admin_check_fails_closed_and_ignores_cross_session_owners(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, extra={"group_allow_admin_from": []}, monkeypatch=monkeypatch)
        a._cross_session_users = {"42"}
        assert a._panel_admin_allowed("chat:100", "42") is False
        assert a._panel_admin_allowed("chat:100", "99") is False
        assert a._panel_admin_allowed("user:42", "42") is True

        # Explicit group admin configuration works even without cross-session owners.
        b = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        b._cross_session_users = set()
        assert b._panel_admin_allowed("chat:100", "42") is True
        assert b._panel_admin_allowed("chat:100", "99") is False

    def test_group_admin_env_and_yaml_config(self, monkeypatch):
        monkeypatch.setenv("MAX_GROUP_ADMIN_USERS", "42, 99")
        monkeypatch.setenv("MAX_BOT_TOKEN", "t")
        cfg = PlatformConfig(enabled=True, token="t", extra={"token": "t"})
        a = adapter.MaxAdapter(cfg)
        assert a.group_allow_admin_from == ["42", "99"]
        seeded = adapter._env_enablement()
        assert seeded["group_allow_admin_from"] == ["42", "99"]
        monkeypatch.delenv("MAX_GROUP_ADMIN_USERS")
        extra = adapter._apply_yaml_config({}, {"group_allow_admin_from": ["7", 8]})
        assert extra == {"group_allow_admin_from": ["7", "8"]}

    def test_group_snapshot_does_not_read_or_leak_member_session(self, tmp_path, monkeypatch):
        a = _make_adapter(tmp_path, monkeypatch=monkeypatch)
        home = tmp_path / "home"
        (home / "sessions").mkdir(parents=True)
        (home / "sessions" / "sessions.json").write_text(
            json.dumps({
                "max:group:secret": {
                    "session_id": "other-user-session",
                    "display_name": "Private task",
                    "last_prompt_tokens": 1234,
                    "total_tokens": 9999,
                    "active_turn_token": "running",
                    "origin": {
                        "platform": "max",
                        "chat_id": "chat:-100",
                        "user_id": "99",
                    },
                }
            }),
            encoding="utf-8",
        )
        monkeypatch.setattr(a, "_panel_hermes_home", lambda: home)
        a._read_session_db_row = MagicMock(return_value={
            "title": "Private task", "total_tokens": 9999, "message_count": 12,
        })
        snap = adapter.MaxAdapter._collect_status_panel_snapshot(a, "chat:-100")
        assert snap["is_group"] is True
        assert snap["session_id"] == ""
        assert snap["title"] == ""
        assert snap["status"] == "idle"
        assert snap["context_used"] == 0
        assert snap["total_tokens"] == 0
        assert snap["message_count"] == 0
        assert snap["yolo"] is False
        a._read_session_db_row.assert_not_called()

        # Group card renders as a chat panel without placeholder session/context rows
        text, _buttons, _hash = adapter.MaxAdapter._render_status_panel(a, snap)
        assert "**Чат** · группа" in text
        assert "new" not in text
        assert "Контекст" not in text
        assert "Сессия" not in text
