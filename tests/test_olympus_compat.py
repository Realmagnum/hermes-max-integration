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
    assert "context" in names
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

    import importlib

    table_cdp_mod = importlib.import_module(f"{adapter.__package__}.mixins.table_cdp")
    monkeypatch.setenv("MAX_BOT_TOKEN", "super-secret-token-value")
    monkeypatch.setenv("MAX_WEBHOOK_SECRET", "super-secret-webhook")
    monkeypatch.setenv("MAX_WEBHOOK_URL", "https://example.invalid/max/webhook")
    monkeypatch.setenv("MAX_TABLE_AS_IMAGE", "true")
    monkeypatch.setenv("MAX_TABLE_LAYOUT", "cards")
    monkeypatch.setenv("MAX_VOICE_AFTER_TEXT", "true")
    monkeypatch.setattr(table_cdp_mod, "_resolve_browser", lambda: "/opt/secret-chromium/chrome")

    payload = registered_rpc["status"]({}, session_id="s-1")
    assert payload == {
        "platform": "max",
        "transport": "webhook",
        "token_configured": True,
        "table_as_image": True,
        "table_layout": "cards",
        "table_renderer": "cdp",
        "chromium_available": True,
        "voice_after_text": True,
        "sessions_resume_full_tail": True,
    }
    serialized = str(payload)
    assert "super-secret-token-value" not in serialized
    assert "super-secret-webhook" not in serialized
    assert "/opt/secret-chromium" not in serialized

    # Pillow fallback when Chromium is missing + sessions_resume_full_tail=false
    monkeypatch.setattr(table_cdp_mod, "_resolve_browser", lambda: None)
    monkeypatch.setenv("MAX_SESSIONS_RESUME_FULL_TAIL", "false")
    pillow_payload = registered_rpc["status"]({}, session_id="s-2")
    assert pillow_payload["table_renderer"] == "pillow"
    assert pillow_payload["chromium_available"] is False
    assert pillow_payload["sessions_resume_full_tail"] is False

    # Disabled table renderer when MAX_TABLE_AS_IMAGE=false
    monkeypatch.setenv("MAX_TABLE_AS_IMAGE", "false")
    disabled_payload = registered_rpc["status"]({}, session_id="s-3")
    assert disabled_payload["table_renderer"] == "disabled"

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


def _run_interactive_setup(monkeypatch, *, yes_no_answers, chromium_path, hermes_bin="/usr/bin/hermes", rc=0):
    import shutil
    import subprocess
    import sys
    import types

    from max.mixins import table_cdp

    saved: dict[str, str] = {}
    prompt_defaults: list[tuple[str, bool]] = []
    ran: list[list[str]] = []
    answers = iter(yes_no_answers)
    text_answers = iter(["tok-123", "0.0.0.0", "8646", "/max/webhook", "12345"])

    fake_setup = types.ModuleType("hermes_cli.setup")
    fake_setup.get_env_value = lambda name: saved.get(name, "")
    fake_setup.save_env_value = lambda name, val: saved.__setitem__(name, val)
    fake_setup.print_header = lambda *_a, **_kw: None
    fake_setup.print_info = lambda *_a, **_kw: None
    fake_setup.print_success = lambda *_a, **_kw: None
    fake_setup.print_warning = lambda *_a, **_kw: None
    fake_setup.prompt = lambda _msg, default="", **_kw: next(text_answers, default)

    def _prompt_yes_no(msg, default=False):
        prompt_defaults.append((msg, default))
        return next(answers, default)

    fake_setup.prompt_yes_no = _prompt_yes_no

    monkeypatch.setitem(sys.modules, "hermes_cli.setup", fake_setup)
    monkeypatch.setattr(table_cdp, "_resolve_browser", lambda: chromium_path)
    monkeypatch.setattr(shutil, "which", lambda name: hermes_bin if name == "hermes" else None)

    def _fake_run(cmd, check=False):
        ran.append(list(cmd))
        return types.SimpleNamespace(returncode=rc)

    monkeypatch.setattr(subprocess, "run", _fake_run)
    adapter.interactive_setup()
    return saved, prompt_defaults, ran


def test_interactive_setup_defaults_tables_and_chromium_download_on(monkeypatch):
    # webhook_secret=False, allow_all=False, enable_tables=True, download_chromium=True
    saved, defaults, ran = _run_interactive_setup(
        monkeypatch, yes_no_answers=[False, False, True, True], chromium_path=None,
    )
    assert saved["MAX_TABLE_AS_IMAGE"] == "true"
    table_prompts = [d for msg, d in defaults if "MAX_TABLE_AS_IMAGE" in msg]
    chromium_prompts = [d for msg, d in defaults if "hermes pm install chromium" in msg]
    assert table_prompts == [True]
    assert chromium_prompts == [True]
    assert ran == [["/usr/bin/hermes", "pm", "install", "chromium"]]


def test_interactive_setup_skips_chromium_download_when_already_installed(monkeypatch):
    saved, defaults, ran = _run_interactive_setup(
        monkeypatch, yes_no_answers=[False, False, True], chromium_path="/usr/bin/chromium",
    )
    assert saved["MAX_TABLE_AS_IMAGE"] == "true"
    assert not [msg for msg, _ in defaults if "hermes pm install chromium" in msg]
    assert ran == []


def test_interactive_setup_respects_user_decline_of_chromium_download(monkeypatch):
    saved, _defaults, ran = _run_interactive_setup(
        monkeypatch, yes_no_answers=[False, False, True, False], chromium_path=None,
    )
    assert saved["MAX_TABLE_AS_IMAGE"] == "true"
    assert ran == []
