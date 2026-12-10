"""Chat-isolated explicit layout control through ingress and send."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from .conftest import dm_message_created, group_message_created


@pytest.mark.asyncio
async def test_command_authorization_scope_and_invalid_args(make_adapter):
    inst = make_adapter(extra={"allow_all_users": True, "table_layout": "table"})
    inst.send = AsyncMock()
    assert await inst._on_message_created(dm_message_created("/tablelayout cards", user_id=1)) is None
    assert inst._chat_table_layouts == {"user:1": "cards"}
    assert inst._table_layout == "table"
    await inst._on_message_created(dm_message_created("/tablelayout", user_id=2, mid="two"))
    assert "table" in inst.send.await_args.args[1]
    await inst._on_message_created(dm_message_created("/tablelayout auto extra", user_id=1, mid="three"))
    assert inst._chat_table_layouts == {"user:1": "cards"}
    await inst._on_message_created(dm_message_created("/tablelayout auto", user_id=1, mid="four"))
    assert inst._chat_table_layouts == {"user:1": "auto"}
    inst._allow_all_users = False
    inst._allowed_users_set = {"1"}
    await inst._on_message_created(dm_message_created("/tablelayout cards", user_id=3, mid="five"))
    assert "user:3" not in inst._chat_table_layouts


@pytest.mark.asyncio
async def test_concurrent_send_keeps_chat_layouts_local(make_adapter, max_api):
    inst = make_adapter(extra={"table_as_image": True})
    inst._chat_table_layouts = {"user:1": "cards", "user:2": "table"}
    calls = []

    async def render(lines, *, layout=None):
        calls.append((lines[-1], layout))
        await asyncio.sleep(0)
        return "image-token"

    inst._render_table_as_image = render
    results = await asyncio.gather(*(
        inst.send(f"user:{user}", f"| A | B |\n|---|---|\n| {user} | value |")
        for user in (1, 2, 3)
    ))
    assert all(result.success for result in results)
    assert calls == [("| 1 | value |", "cards"), ("| 2 | value |", "table"), ("| 3 | value |", None)]
    assert inst._table_layout == "auto"



@pytest.mark.asyncio
async def test_group_command_respects_policy_and_dedup(make_adapter):
    inst = make_adapter(extra={"allow_all_users": True, "group_policy": "open"})
    inst.send = AsyncMock()
    update = group_message_created("/tablelayout cards", chat_id=-100, user_id=1)
    await inst._on_message_created(update)
    assert inst._chat_table_layouts == {"chat:-100": "cards"}
    await inst._on_message_created(update)
    assert inst.send.await_count == 1
    inst._group_policy = "closed"
    await inst._on_message_created(group_message_created("/tablelayout table", mid="denied", chat_id=-200))
    assert inst._chat_table_layouts == {"chat:-100": "cards"}
    bot = dm_message_created("/tablelayout table", mid="bot", user_id=2)
    bot["message"]["sender"]["is_bot"] = True
    await inst._on_message_created(bot)
    assert inst._chat_table_layouts == {"chat:-100": "cards"}


@pytest.mark.asyncio
async def test_renderer_override_does_not_change_default(make_adapter, monkeypatch, tmp_path):
    from max.mixins import table_renderer

    inst = make_adapter(extra={"table_layout": "table"})
    inst._table_image_dir = tmp_path
    inst._upload = AsyncMock(return_value="image-token")
    render = AsyncMock(return_value=True)
    monkeypatch.setattr(table_renderer, "render_html_to_png", render)
    lines = ["| A | B |", "|---|---|", "| 1 | value |"]
    assert await inst._render_table_as_image(lines, layout="cards") == "image-token"
    assert 'data-layout="cards"' in render.await_args.args[0]
    assert inst._table_layout == "table"
    assert await inst._render_table_as_image(lines) == "image-token"
    assert 'data-layout="table"' in render.await_args.args[0]


_TABLE = "| A | B |\n|---|---|\n| 1 | 2 |"


@pytest.mark.asyncio
@pytest.mark.parametrize("intervening", ["\n", "\nAn explanation\n", "\n| invalid | row |\n\n"])
async def test_marker_requires_immediately_adjacent_valid_table(make_adapter, max_api, intervening):
    inst = make_adapter(extra={"table_as_image": True})
    inst._chat_table_layouts = {"user:1": "table"}
    render = AsyncMock(return_value="image-token")
    inst._render_table_as_image = render
    result = await inst.send("user:1", "<!-- max-table:cards -->\n" + intervening + _TABLE)
    assert result.success
    assert render.await_count == 1
    assert render.await_args.kwargs == {"layout": "table"}


@pytest.mark.asyncio
@pytest.mark.parametrize("image_mode", [True, False])
@pytest.mark.parametrize("opening, inner, closing", [
    ("```markdown", "~~~", "```"),
    ("~~~~markdown", "~~~", "~~~~"),
    ("````markdown", "```", "````"),
])
async def test_fenced_marker_and_table_remain_literal(
        make_adapter, max_api, image_mode, opening, inner, closing):
    inst = make_adapter(extra={"table_as_image": image_mode})
    render = AsyncMock(return_value="image-token")
    inst._render_table_as_image = render
    literal = opening + "\n" + inner + "\n<!-- max-table:cards -->\n" + _TABLE + "\n" + closing
    result = await inst.send("user:1", literal + "\n" + _TABLE)
    assert result.success
    assert render.await_count == int(image_mode)
    if image_mode:
        assert render.await_args.kwargs == {}
    sent = "\n".join(max_api.json_body(call).get("text", "") for call in max_api.calls("POST", "/messages"))
    assert literal in sent


@pytest.mark.asyncio
async def test_layout_preference_is_snapshotted_for_entire_send(make_adapter, max_api):
    inst = make_adapter(extra={"table_as_image": True})
    inst._chat_table_layouts = {"user:1": "table"}
    started, resume = asyncio.Event(), asyncio.Event()
    layouts = []

    async def render(lines, *, layout=None):
        layouts.append(layout)
        if len(layouts) == 1:
            started.set()
            await resume.wait()
        return "image-token"

    inst._render_table_as_image = render
    pending = asyncio.create_task(inst.send("user:1", _TABLE + "\n\n" + _TABLE))
    await asyncio.wait_for(started.wait(), timeout=2)
    inst._chat_table_layouts["user:1"] = "cards"
    resume.set()
    assert (await pending).success
    assert layouts == ["table", "table"]
    assert (await inst.send("user:1", _TABLE)).success
    assert layouts == ["table", "table", "cards"]
