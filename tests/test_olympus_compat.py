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

