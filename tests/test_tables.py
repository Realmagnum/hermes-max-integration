"""Tests for markdown table conversion to MAX-compatible format."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import adapter


class TestConvertMarkdownTables:
    """Tests for _convert_markdown_tables."""

    def test_simple_table(self):
        text = """Some text before.

| Name | Value | Status |
|------|-------|--------|
| foo  | 42    | ok     |
| bar  | 99    | fail   |

After text."""

        result = adapter.MaxAdapter._convert_markdown_tables(text)

        # Should render as backtick-wrapped monospace lines
        assert "`-------" in result
        assert "`| Name" in result
        assert "`| foo" in result
        assert "Value" in result
        assert "Status" in result
        assert "bar" in result
        # Original text preserved
        assert "Some text before" in result
        assert "After text" in result
        # Original pipe table syntax should be gone
        assert "|------|" not in result
        # No fenced code blocks or HTML
        assert "```" not in result
        assert "<pre>" not in result

    def test_no_table_unchanged(self):
        text = "Just plain text without any tables."
        result = adapter.MaxAdapter._convert_markdown_tables(text)
        assert result == text

    def test_multiple_tables(self):
        text = """First table:

| A | B |
|---|---|
| 1 | 2 |

Middle text.

| X | Y |
|---|---|
| 3 | 4 |"""

        result = adapter.MaxAdapter._convert_markdown_tables(text)

        # Both tables converted — each line backtick-wrapped
        assert result.count("`-------") >= 4  # 2 tables × (top + bottom)
        assert "1" in result
        assert "2" in result
        assert "3" in result
        assert "4" in result
        assert "Middle text" in result
        assert "First table" in result

    def test_wide_columns_capped(self):
        text = """| VeryLongColumnNameThatExceeds | Short |
|-------------------------------|-------|
| very_long_value_here_too      | ok    |"""

        result = adapter.MaxAdapter._convert_markdown_tables(text)

        # Long tokens are NOT truncated — ZWSP soft breaks (every 15 chars)
        # keep them wrappable on mobile (table-renderer fix d7e003c / 2d46046)
        assert "VeryLongColumnN\u200bameThatExceeds" in result
        assert "very_long_value\u200b_here_too" in result
        assert "Short" in result
        assert "ok" in result

    def test_single_column_table(self):
        text = """| Item |
|------|
| one  |
| two  |"""

        result = adapter.MaxAdapter._convert_markdown_tables(text)

        # Backtick-wrapped separator line
        assert "`-------" in result
        assert "`| Item" in result
        assert "`| one" in result
        assert "two" in result

    def test_markdown_formatting_in_cells(self):
        text = """| Feature | Status |
|---------|--------|
| **Bold** | ✅ |
| *Italic* | ❌ |"""

        result = adapter.MaxAdapter._convert_markdown_tables(text)

        # Markdown formatting in cells is preserved
        assert "**Bold**" in result
        assert "*Italic*" in result
        assert "✅" in result

    def test_empty_cells(self):
        text = """| A | B | C |
|---|---|---|---|
| 1 |   | 3 |
|   | 2 |   |"""

        result = adapter.MaxAdapter._convert_markdown_tables(text)

        # Backtick-wrapped empty cells
        assert "`-------" in result
        assert "1" in result
        assert "3" in result
        assert "2" in result


class TestRenderTableAsImageCache:
    """Cache and fallback behavior through the actual table image entrypoint."""

    TABLE_LINES = ("| Name | Value |", "|------|-------|", "| foo | 42 |")
    PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c49444154789c63f8ffff3f0005fe02fe0def46b80000000049454e44ae426082")

    async def _make_adapter(self, tmp_path, mode="auto"):
        inst = object.__new__(adapter.MaxAdapter)
        inst._table_image_dir = tmp_path
        inst._table_as_image = True
        inst._table_layout = mode
        inst._upload = AsyncMock(return_value="token-123")
        return inst

    @pytest.mark.asyncio
    async def test_cdp_cache_hit_reuses_png(self, tmp_path, monkeypatch):
        inst = await self._make_adapter(tmp_path)
        cached = inst._table_cache_path(self.TABLE_LINES, "cdp:auto:table")
        cached.write_bytes(self.PNG)
        render = AsyncMock(return_value=True)
        monkeypatch.setattr("max.mixins.table_renderer.render_html_to_png", render)
        assert await inst._render_table_as_image(self.TABLE_LINES) == "token-123"
        render.assert_not_awaited()
        inst._upload.assert_awaited_once_with(str(cached), "image")

    @pytest.mark.asyncio
    async def test_layout_and_engine_cache_keys_do_not_collide(self, tmp_path, monkeypatch):
        inst = await self._make_adapter(tmp_path, "cards")
        inst._table_cache_path(self.TABLE_LINES, "cdp:table:table").write_bytes(self.PNG)
        inst._table_cache_path(self.TABLE_LINES, "pillow:cards:cards").write_bytes(b"old")
        render = AsyncMock(return_value=True)
        monkeypatch.setattr("max.mixins.table_renderer.render_html_to_png", render)
        assert await inst._render_table_as_image(self.TABLE_LINES) == "token-123"
        render.assert_awaited_once()
        assert 'data-layout="cards"' in render.await_args.args[0]
        assert render.await_args.args[1] == inst._table_cache_path(self.TABLE_LINES, "cdp:cards:cards")

    @pytest.mark.asyncio
    async def test_corrupt_cdp_cache_is_regenerated(self, tmp_path, monkeypatch):
        inst = await self._make_adapter(tmp_path)
        inst._table_cache_path(self.TABLE_LINES, "cdp:auto:table").write_bytes(b"broken")
        render = AsyncMock(return_value=True)
        monkeypatch.setattr("max.mixins.table_renderer.render_html_to_png", render)
        assert await inst._render_table_as_image(self.TABLE_LINES) == "token-123"
        render.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_missing_browser_falls_back_to_pillow_key(self, tmp_path, monkeypatch, caplog):
        inst = await self._make_adapter(tmp_path)
        monkeypatch.setattr("max.mixins.table_renderer.render_html_to_png", AsyncMock(return_value=False))
        assert await inst._render_table_as_image(self.TABLE_LINES) == "token-123"
        expected = inst._table_cache_path(self.TABLE_LINES, "pillow:auto:table")
        inst._upload.assert_awaited_once_with(str(expected), "image")
        assert expected.read_bytes().startswith(b"\x89PNG")
        assert "falling back to Pillow table" in caplog.text

    @pytest.mark.asyncio
    async def test_corrupt_pillow_cache_is_regenerated(self, tmp_path, monkeypatch):
        inst = await self._make_adapter(tmp_path)
        cached = inst._table_cache_path(self.TABLE_LINES, "pillow:auto:table")
        cached.write_bytes(b"partial-png")
        monkeypatch.setattr("max.mixins.table_renderer.render_html_to_png", AsyncMock(return_value=False))
        assert await inst._render_table_as_image(self.TABLE_LINES) == "token-123"
        assert cached.read_bytes().startswith(bytes.fromhex("89504e47"))
        inst._upload.assert_awaited_once_with(str(cached), "image")

    @pytest.mark.asyncio
    async def test_failed_pillow_atomic_replace_keeps_existing_image(self, tmp_path, monkeypatch):
        inst = await self._make_adapter(tmp_path)
        cached = inst._table_cache_path(self.TABLE_LINES, "pillow:auto:table")
        cached.write_bytes(b"previous-partial")
        monkeypatch.setattr("max.mixins.table_renderer.render_html_to_png", AsyncMock(return_value=False))

        def fail_replace(_source, _destination):
            raise OSError("simulated replacement failure")

        monkeypatch.setattr("max.mixins.table_renderer.os.replace", fail_replace)
        assert await inst._render_table_as_image(self.TABLE_LINES) is None
        assert cached.read_bytes() == b"previous-partial"
        assert not list(tmp_path.glob("*.tmp"))
        inst._upload.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_cards_failure_preserves_text_instead_of_silently_switching_layout(self, tmp_path, monkeypatch, caplog):
        inst = await self._make_adapter(tmp_path, "cards")
        monkeypatch.setattr("max.mixins.table_renderer.render_html_to_png", AsyncMock(return_value=False))
        assert await inst._render_table_as_image(self.TABLE_LINES) is None
        inst._upload.assert_not_awaited()
        assert "explicit cards unavailable; retaining table as text" in caplog.text

    @pytest.mark.asyncio
    async def test_cards_failure_sends_source_values_as_text(self, make_adapter, max_api, monkeypatch):
        max_api.route("POST", "/messages", 200, {"message": {"body": {"mid": "test-mid"}}})
        inst = make_adapter(extra={"table_as_image": True, "table_layout": "cards"})
        monkeypatch.setattr("max.mixins.table_renderer.render_html_to_png", AsyncMock(return_value=False))
        result = await inst.send("user:42", "\n".join(self.TABLE_LINES))
        assert result.success
        bodies = [max_api.json_body(call) for call in max_api.calls("POST", "/messages")]
        assert len(bodies) == 1 and "attachments" not in bodies[0]
        assert bodies[0]["text"].startswith("📋 список")
        assert all(value in bodies[0]["text"] for value in ("Name", "Value", "foo", "42"))
        assert "format" not in bodies[0]

    @pytest.mark.asyncio
    async def test_cdp_upload_failure_uses_pillow_fallback(self, tmp_path, monkeypatch):
        inst = await self._make_adapter(tmp_path)
        inst._upload = AsyncMock(side_effect=[None, "fallback-token"])
        monkeypatch.setattr("max.mixins.table_renderer.render_html_to_png", AsyncMock(return_value=True))
        assert await inst._render_table_as_image(self.TABLE_LINES) == "fallback-token"
        assert inst._upload.await_args.args[0] == str(inst._table_cache_path(self.TABLE_LINES, "pillow:auto:table"))


class TestTableLayoutConfig:
    def test_core_yaml_hook_bridges_nested_platform_configuration(self, max_config, monkeypatch):
        from gateway.config_loader import apply_plugin_yaml_hooks

        monkeypatch.delenv("MAX_TABLE_LAYOUT", raising=False)
        monkeypatch.delenv("MAX_TABLE_AS_IMAGE", raising=False)
        yaml_cfg = {"platforms": {"max": {"table_layout": "cards", "table_as_image": True}}}
        entry = SimpleNamespace(name="max", apply_yaml_config_fn=adapter._apply_yaml_config)
        registry = SimpleNamespace(all_entries=lambda: [entry])
        platforms = {}
        apply_plugin_yaml_hooks(yaml_cfg, None, platforms, registry)
        max_config.extra.update(platforms["max"]["extra"])
        instance = adapter.MaxAdapter(max_config)
        assert instance._table_layout == "cards"
        assert instance._table_as_image is True

    def test_yaml_bridge_carries_layout_and_image_switch(self, max_config, monkeypatch):
        monkeypatch.delenv("MAX_TABLE_LAYOUT", raising=False)
        monkeypatch.delenv("MAX_TABLE_AS_IMAGE", raising=False)
        values = adapter._apply_yaml_config({}, {"table_layout": "cards", "table_as_image": True})
        max_config.extra.update(values)
        instance = adapter.MaxAdapter(max_config)
        assert instance._table_layout == "cards"
        assert instance._table_as_image is True

    def test_default_and_extra(self, max_config, monkeypatch):
        monkeypatch.delenv("MAX_TABLE_LAYOUT", raising=False)
        assert adapter.MaxAdapter(max_config)._table_layout == "auto"
        max_config.extra["table_layout"] = "cards"
        assert adapter.MaxAdapter(max_config)._table_layout == "cards"

    def test_environment_overrides_extra(self, max_config, monkeypatch):
        max_config.extra["table_layout"] = "cards"
        monkeypatch.setenv("MAX_TABLE_LAYOUT", "TABLE")
        assert adapter.MaxAdapter(max_config)._table_layout == "table"

    def test_invalid_mode_warns_and_uses_auto(self, max_config, monkeypatch, caplog):
        monkeypatch.setenv("MAX_TABLE_LAYOUT", "not-a-mode")
        assert adapter.MaxAdapter(max_config)._table_layout == "auto"
        assert "invalid table layout" in caplog.text
