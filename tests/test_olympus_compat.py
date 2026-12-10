"""Regression tests for Hermes Agent v1.0.0 (Olympus) compatibility (OLY-001..004)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

import adapter

ROOT = Path(__file__).resolve().parents[1]
_ALLOWED_CONFIG_TYPES = frozenset({"str", "int", "float", "bool", "secret"})


def test_plugin_yaml_config_schema_valid_for_hermes_plugins_config():
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    schema = manifest.get("config_schema")
    assert isinstance(schema, dict) and schema, "plugin.yaml must declare config_schema"
    for key in (
        "table_as_image",
        "table_layout",
        "voice_after_text",
        "voice_failure_notice",
        "group_policy",
        "cross_session",
        "sessions_limit",
        "sessions_default_all",
        "edit_throttle",
    ):
        assert key in schema, f"missing config_schema.{key}"
    for key, spec in schema.items():
        assert isinstance(spec, dict), f"config_schema.{key} must be a mapping"
        assert str(spec.get("type", "")).lower() in _ALLOWED_CONFIG_TYPES, key
        assert isinstance(spec.get("required"), bool), key
        assert spec.get("description"), key


@pytest.mark.asyncio
async def test_register_bot_commands_includes_mute_within_max_limit(make_adapter):
    inst = make_adapter()
    resp = MagicMock(status_code=200)
    inst._http_client = AsyncMock()
    inst._http_client.patch = AsyncMock(return_value=resp)

    await inst._set_bot_commands()

    sent = inst._http_client.patch.call_args.kwargs["json"]["commands"]
    names = [cmd["name"] for cmd in sent]
    assert "mute" in names
    assert len(names) <= 32


def test_register_exposes_status_rpc_on_v1_and_skips_on_minimum_core(monkeypatch):
    registered_rpc: dict[str, object] = {}

    class _CtxV1:
        def register_platform(self, **_kwargs):
            return None

        def register_tool(self, **_kwargs):
            return None

        def register_hook(self, *_args, **_kwargs):
            return None

        def register_skill(self, *_args, **_kwargs):
            return None

        def register_cli_command(self, **_kwargs):
            return None

        def register_rpc(self, name, handler):
            registered_rpc[name] = handler

    adapter.register(_CtxV1())
    assert "status" in registered_rpc

    monkeypatch.setenv("MAX_BOT_TOKEN", "super-secret-token-value")
    monkeypatch.setenv("MAX_WEBHOOK_SECRET", "super-secret-webhook")
    monkeypatch.setenv("MAX_WEBHOOK_URL", "https://example.invalid/max/webhook")
    monkeypatch.setenv("MAX_TABLE_AS_IMAGE", "true")
    monkeypatch.setenv("MAX_TABLE_LAYOUT", "cards")
    monkeypatch.setenv("MAX_VOICE_AFTER_TEXT", "true")

    payload = registered_rpc["status"]({}, session_id="s-1")
    assert payload == {
        "platform": "max",
        "transport": "webhook",
        "token_configured": True,
        "table_as_image": True,
        "table_layout": "cards",
        "voice_after_text": True,
    }
    serialized = str(payload)
    assert "super-secret-token-value" not in serialized
    assert "super-secret-webhook" not in serialized

    class _CtxMinCore:
        def register_platform(self, **_kwargs):
            return None

        def register_tool(self, **_kwargs):
            return None

        def register_hook(self, *_args, **_kwargs):
            return None

        def register_skill(self, *_args, **_kwargs):
            return None

    # Must not raise when register_rpc / register_cli_command are absent.
    adapter.register(_CtxMinCore())


@pytest.mark.asyncio
async def test_hot_reload_disconnect_cancels_pending_voice_tasks(make_adapter):
    inst = make_adapter()
    inst._running = True
    inst._shutdown_transport = AsyncMock()
    inst._mark_disconnected = MagicMock()

    started = asyncio.Event()

    async def _slow_voice():
        started.set()
        await asyncio.sleep(60)

    task = asyncio.create_task(_slow_voice())
    inst._voice_after_text_tasks.add(task)
    task.add_done_callback(inst._voice_after_text_tasks.discard)
    await started.wait()

    await inst.disconnect()

    assert task.cancelled()
    assert not inst._voice_after_text_tasks
    assert inst._running is False
    inst._shutdown_transport.assert_awaited_once()
    inst._mark_disconnected.assert_called_once()
