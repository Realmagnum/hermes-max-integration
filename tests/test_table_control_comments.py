"""Control comments never escape a MAX message as conversational text."""
from unittest.mock import AsyncMock

import pytest

from adapter import _strip_table_controls_for_edit


@pytest.mark.asyncio
@pytest.mark.parametrize("image_mode", [False, True])
@pytest.mark.parametrize(("message", "expected"), [
    ("<!-- max-table:list -->- Товар А — 2 шт.\n- Товар Б — 3 шт.", "- Товар А — 2 шт.\n- Товар Б — 3 шт."),
    ("До <!-- MAX-TABLE:unknown -->после", "До после"),
    ("Товар A <!-- max-table:cards --> — 2 шт.", "Товар A  — 2 шт."),
    ("```html\n<!-- max-table:list -->\n```\n<!-- max-table:list -->Текст", "```html\n<!-- max-table:list -->\n```\nТекст"),
])
async def test_control_comments_are_private_and_other_text_is_preserved(make_adapter, max_api, image_mode, message, expected):
    inst = make_adapter(extra={"table_as_image": image_mode})
    result = await inst.send("user:1", message)
    assert result.success
    calls = max_api.calls("POST", "/messages")
    assert max_api.json_body(calls[-1])["text"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["table", "cards"])
async def test_inline_supported_marker_before_pipe_table_selects_layout(make_adapter, max_api, mode):
    inst = make_adapter(extra={"table_as_image": True})
    inst._render_table_as_image = AsyncMock(return_value="image-token")
    result = await inst.send("user:1", f"<!-- max-table:{mode} -->| A | B |\n|---|---|\n| one | two |")
    assert result.success
    assert inst._render_table_as_image.await_args.kwargs == {"layout": mode}
    assert "max-table" not in max_api.json_body(max_api.calls("POST", "/messages")[-1])["text"]


@pytest.mark.asyncio
async def test_stream_edit_does_not_expose_control_comments(make_adapter, max_api):
    inst = make_adapter()
    inst.send_typing = AsyncMock()
    result = await inst.edit_message("user:1", "mid", "<!-- max-table:list -->- data\n```html\n<!-- max-table:list -->\n```", finalize=True)
    assert result.success
    body = max_api.json_body(max_api.calls("PUT", "/messages")[-1])["text"]
    assert body == "- data\n```html\n<!-- max-table:list -->\n```"


def test_inline_code_keeps_literal_control_like_data():
    value = "| HTML | `<!-- max-table:list -->` | ``<!-- max-table:cards -->`` |"
    assert _strip_table_controls_for_edit(value + " <!-- max-table:bad -->") == value + " "


@pytest.mark.asyncio
async def test_table_renderer_receives_literal_control_in_inline_code(make_adapter):
    inst = make_adapter(extra={"table_as_image": True})
    inst._render_table_as_image = AsyncMock(return_value="image-token")
    value = "| HTML | `<!-- max-table:list -->` |"
    await inst.send("user:1", "| Kind | Value |\n|---|---|\n" + value)
    assert inst._render_table_as_image.await_args.args[0][-1] == value
