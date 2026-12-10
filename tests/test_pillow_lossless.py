"""Pillow must never silently change user data when Chromium is unavailable."""
from unittest.mock import AsyncMock

import pytest
from max.mixins import table_renderer


@pytest.mark.parametrize('value', [
    'динамика 📊 рынка', 'добавить ℹ сведения', '[OK] literal', '✅ выполнено',
    'Цена  10', 'до**жирно**после', 'e\u0301', 'URL\u200dpart', 'مرحبا',
])
def test_lossy_pillow_values_rejected(value):
    assert not table_renderer._pillow_can_preserve_text([['Название'], [value]])


def test_normal_cyrillic_can_use_pillow_if_font_supports_it():
    assert table_renderer._pillow_can_preserve_text([['Название'], ['Товар А'], ['42']])


def test_missing_font_glyph_rejected():
    class FakeFont:
        def getmask(self, char):
            class Mask:
                size = (1, 1)
                def __bytes__(self):
                    return b'\x00' if char in ('\U0010ffff', 'Ж') else b'\x01'
            return Mask()
    assert not table_renderer._pillow_fonts_cover_text([['Ж']], (FakeFont(),))
    assert table_renderer._pillow_fonts_cover_text([['A']], (FakeFont(),))


@pytest.mark.asyncio
async def test_cached_pillow_cannot_hide_source_data_loss(make_adapter, monkeypatch, tmp_path):
    inst = make_adapter(extra={'table_as_image': True, 'table_layout': 'table'})
    inst._table_image_dir = tmp_path
    lines = ['| Название |', '|---|', '| динамика 📊 рынка |']
    cached = inst._table_cache_path(lines, 'pillow:table:table')
    cached.write_bytes(bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c49444154789c63f8ffff3f0005fe02fe0def46b80000000049454e44ae426082'))
    monkeypatch.setattr(table_renderer, 'render_html_to_png', AsyncMock(return_value=False))
    inst._upload = AsyncMock(return_value='token')
    assert await inst._render_table_as_image(lines) is None
    inst._upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_cdp_still_renders_emoji_when_it_succeeds(make_adapter, monkeypatch, tmp_path):
    inst = make_adapter(extra={'table_as_image': True, 'table_layout': 'table'})
    inst._table_image_dir = tmp_path
    monkeypatch.setattr(table_renderer, 'render_html_to_png', AsyncMock(return_value=True))
    inst._upload = AsyncMock(return_value='token')
    token = await inst._render_table_as_image(['| Название |', '|---|', '| динамика 📊 рынка |'])
    assert token == 'token' and token.layout == 'table'


@pytest.mark.asyncio
async def test_real_send_fallback_retains_source_when_pillow_is_unsafe(make_adapter, max_api, monkeypatch, tmp_path):
    inst = make_adapter(extra={'table_as_image': True, 'table_layout': 'table'})
    inst._table_image_dir = tmp_path
    monkeypatch.setattr(table_renderer, 'render_html_to_png', AsyncMock(return_value=False))
    inst._upload = AsyncMock(return_value='token')
    source = '| Поле | Значение |\n|---|---|\n| график 📊 | ℹ [OK] <важно> |'
    result = await inst.send('user:1', source)
    assert result.success
    bodies = [max_api.json_body(req) for req in max_api.calls('POST', '/messages')]
    plain = ''.join(body['text'] for body in bodies)
    assert all(value in plain for value in ('график 📊', 'ℹ [OK] <важно>'))
    assert all('attachments' not in body for body in bodies)
    inst._upload.assert_not_awaited()

@pytest.mark.asyncio
async def test_pillow_supports_cyrillic_when_real_font_has_glyphs(make_adapter, monkeypatch, tmp_path):
    inst = make_adapter(extra={'table_as_image': True, 'table_layout': 'table'})
    inst._table_image_dir = tmp_path
    monkeypatch.setattr(table_renderer, 'render_html_to_png', AsyncMock(return_value=False))
    inst._upload = AsyncMock(return_value='token')
    lines = ['| Название |', '|---|', '| Товар А |']
    token = await inst._render_table_as_image(lines)
    assert token == 'token' and token.layout == 'table'
    assert inst._upload.await_args.args[0].endswith('.png')

@pytest.mark.asyncio
async def test_pillow_wraps_long_word_losslessly(make_adapter, monkeypatch, tmp_path):
    inst = make_adapter(extra={'table_as_image': True, 'table_layout': 'table'})
    inst._table_image_dir = tmp_path
    monkeypatch.setattr(table_renderer, 'render_html_to_png', AsyncMock(return_value=False))
    inst._upload = AsyncMock(return_value='token')
    value = 'W' * 100
    token = await inst._render_table_as_image(['| Name |', '|---|', '| ' + value + ' |'])
    assert token == 'token' and token.layout == 'table'
    assert inst._upload.await_args.args[0].endswith('.png')


@pytest.mark.asyncio
async def test_pillow_widens_dense_table_within_supported_limit(make_adapter, monkeypatch, tmp_path):
    inst = make_adapter(extra={'table_as_image': True, 'table_layout': 'table'})
    inst._table_image_dir = tmp_path
    monkeypatch.setattr(table_renderer, 'render_html_to_png', AsyncMock(return_value=False))
    inst._upload = AsyncMock(return_value='token')
    cells = ['word' * 30 for _ in range(6)]
    lines = ['| ' + ' | '.join('ABCDEF') + ' |', '| ' + ' | '.join(['---'] * 6) + ' |', '| ' + ' | '.join(cells) + ' |']
    token = await inst._render_table_as_image(lines)
    assert token == 'token' and token.layout == 'table'
    assert inst._upload.await_args.args[0].endswith('.png')


@pytest.mark.asyncio
async def test_pillow_too_many_columns_returns_none_without_cropping(make_adapter, monkeypatch, tmp_path):
    inst = make_adapter(extra={'table_as_image': True, 'table_layout': 'table'})
    inst._table_image_dir = tmp_path
    monkeypatch.setattr(table_renderer, 'render_html_to_png', AsyncMock(return_value=False))
    inst._upload = AsyncMock(return_value='token')
    headers = [f'h{i}' for i in range(50)]
    lines = ['| ' + ' | '.join(headers) + ' |', '| ' + ' | '.join(['---'] * 50) + ' |', '| ' + ' | '.join(['abc' * 50] * 50) + ' |']
    assert await inst._render_table_as_image(lines) is None
    inst._upload.assert_not_awaited()
