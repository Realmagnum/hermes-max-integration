"""Image captions follow the layout actually rendered, including fallback."""
import copy
import pickle
from unittest.mock import AsyncMock

import pytest
from max.mixins import table_renderer

LINES = '| Товар | Количество |\n|---|---|\n| Товар А | 2 шт. |'
PNG = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c49444154789c63f8ffff3f0005fe02fe0def46b80000000049454e44ae426082')

@pytest.mark.asyncio
@pytest.mark.parametrize(('selected', 'cdp_ok', 'cache', 'label'), [
    ('cards', True, False, '📋 _список_'),
    ('cards', True, True, '📋 _список_'),
    ('table', True, False, '📊 _таблица_'),
    ('cards', False, False, '📊 _таблица_'),
    ('cards', False, True, '📊 _таблица_'),
])
async def test_auto_caption_uses_actual_engine_layout(make_adapter, max_api, monkeypatch, tmp_path, selected, cdp_ok, cache, label):
    inst = make_adapter(extra={'table_as_image': True, 'table_layout': 'auto'})
    inst._table_image_dir = tmp_path
    inst._upload = AsyncMock(return_value='token')
    monkeypatch.setattr(table_renderer, 'select_layout', lambda *_: selected)
    monkeypatch.setattr(table_renderer, 'render_html_to_png', AsyncMock(return_value=cdp_ok))
    if cache:
        lines = LINES.splitlines()
        engine = f'cdp:auto:{selected}' if cdp_ok else f'pillow:auto:{selected}'
        inst._table_cache_path(lines, engine).write_bytes(PNG)
    result = await inst.send('user:1', LINES)
    assert result.success
    bodies = [max_api.json_body(c) for c in max_api.calls('POST', '/messages')]
    body = bodies[0]
    if label == '📋 _список_':
        assert len(bodies) == 1
        assert body['text'] == '📋 список\n\nТовар: Товар А\nКоличество: 2 шт.'
        assert 'format' not in body
    else:
        assert len(bodies) == 1 and body['text'] == label
    assert body['attachments'][0]['payload']['token'] == 'token'
    assert type(body['attachments'][0]['payload']['token']) is str


def test_image_token_copy_pickle_preserves_layout():
    token = table_renderer.TableImageToken('opaque-token', 'cards')
    for value in (copy.copy(token), copy.deepcopy(token), pickle.loads(pickle.dumps(token))):
        assert value == token and value.layout == 'cards'

@pytest.mark.asyncio
async def test_multiple_images_each_has_its_own_caption(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(side_effect=[
        table_renderer.TableImageToken('first', 'cards'),
        table_renderer.TableImageToken('second', 'table'),
    ])
    result = await inst.send('user:1', f'<!-- max-table:cards -->\n{LINES}\n\n<!-- max-table:table -->\n{LINES}')
    assert result.success
    bodies = [max_api.json_body(c) for c in max_api.calls('POST', '/messages')]
    body = bodies[0]
    assert body['text'] == '📋 список\n\nТовар: Товар А\nКоличество: 2 шт.\n\n📊 таблица'
    assert len(bodies) == 1 and 'format' not in body
    assert [a['payload']['token'] for a in body['attachments']] == ['first', 'second']

@pytest.mark.asyncio
async def test_failed_image_has_no_image_caption(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=None)
    result = await inst.send('user:1', f'<!-- max-table:cards -->\n{LINES}')
    assert result.success
    bodies = [max_api.json_body(call) for call in max_api.calls('POST', '/messages')]
    assert bodies[0]['text'] == '📋 список\n\nТовар: Товар А\nКоличество: 2 шт.'
    assert len(bodies) == 1 and 'attachments' not in bodies[0] and 'format' not in bodies[0]

@pytest.mark.asyncio
async def test_cards_text_preserves_rows_empty_cells_and_escaped_pipe(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    source = '| Имя | Описание |\n|---|---|\n| А | красный \\| синий |\n| - | - |\n| Б | |'
    result = await inst.send('user:1', '<!-- max-table:cards -->\n' + source)
    assert result.success
    body = max_api.json_body(max_api.calls('POST', '/messages')[-1])
    assert 'format' not in body
    assert body['text'] == ('📋 список\n\nИмя: А\nОписание: красный | синий\n\n'
                            'Имя: -\nОписание: -\n\nИмя: Б\nОписание: пусто')
    rows, _ = inst._parse_table_rows(source.splitlines())
    assert rows[1] == ['А', 'красный | синий'] and rows[2] == ['-', '-']

@pytest.mark.asyncio
async def test_long_cards_text_is_not_truncated(make_adapter, max_api):
    import re
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    value = 'Я' * 8200
    source = f'| Поле |\n|---|\n| {value} |'
    result = await inst.send('user:1', '<!-- max-table:cards -->\n' + source)
    assert result.success
    bodies = [max_api.json_body(c) for c in max_api.calls('POST', '/messages')]
    text = ''.join(re.sub(r'^\(\d+/\d+\)\n', '', b['text']) for b in bodies[1:])
    assert text == 'Поле: ' + value
    assert len(bodies) > 1 and len(bodies[0]['attachments']) == 1
    assert all(len(body['text']) <= 4000 for body in bodies)


def test_header_only_cards_keep_headers_and_explain_empty():
    from max.mixins.table_renderer import TableRendererMixin
    assert TableRendererMixin._render_cards_text(['| Имя | Значение |', '|---|---|']) == 'Имя · Значение\nНет строк данных'

@pytest.mark.asyncio
async def test_copy_is_plain_text_preserving_literal_links_and_visible_formatting(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    source = '| **Название** | Адрес |\n|---|---|\n| *Товар* | [Док](https://example.test/a_b) |'
    result = await inst.send('user:1', '<!-- max-table:cards -->\n' + source)
    assert result.success
    body = max_api.json_body(max_api.calls('POST', '/messages')[-1])
    assert body['text'] == '📋 список\n\nНазвание: Товар\nАдрес: [Док](https://example.test/a_b)'
    assert 'format' not in body

@pytest.mark.asyncio
async def test_very_long_card_copy_is_complete_text_file(make_adapter, max_api, tmp_path):
    inst = make_adapter(extra={'table_as_image': True})
    inst._table_image_dir = tmp_path
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('image-token', 'cards'))
    captured = []
    async def upload(path, media_type):
        assert media_type == 'file'
        captured.append((path, __import__('pathlib').Path(path).read_text(encoding='utf-8')))
        return 'file-token'
    inst._upload = upload
    value = 'Я' * 33000
    result = await inst.send('user:1', '<!-- max-table:cards -->\n| Поле |\n|---|\n| ' + value + ' |')
    assert result.success and captured[0][1] == 'Поле: ' + value
    assert not __import__('pathlib').Path(captured[0][0]).exists()
    bodies = [max_api.json_body(c) for c in max_api.calls('POST', '/messages')]
    assert len(bodies) == 2
    assert bodies[1]['attachments'] == [{'type': 'file', 'payload': {'token': 'file-token'}}]

@pytest.mark.asyncio
async def test_copy_transport_failure_is_reported(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    def respond(request):
        body = max_api.json_body(request)
        if 'attachments' in body or body.get('text', '').startswith('Не удалось'):
            return 200, {'message': {'body': {'mid': 'main'}}}
        return 503, {'error': 'temporary'}
    max_api.route('POST', '/messages', json_body=respond)
    result = await inst.send('user:1', '**Введение**\n<!-- max-table:cards -->\n' + LINES)
    assert not result.success and 'copy' in result.error
    requests = max_api.calls('POST', '/messages')
    assert len(requests) == 3
    assert 'Не удалось отправить текстовые данные' in max_api.json_body(requests[-1])['text']

@pytest.mark.asyncio
async def test_large_copy_upload_failure_is_reported_and_temp_file_removed(make_adapter, tmp_path):
    inst = make_adapter(extra={'table_as_image': True})
    inst._table_image_dir = tmp_path
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    inst._upload = AsyncMock(return_value=None)
    source = '| Поле |\n|---|\n| ' + ('Я' * 33000) + ' |'
    result = await inst.send('user:1', '<!-- max-table:cards -->\n' + source)
    assert not result.success and 'file' in result.error
    assert not list(tmp_path.iterdir())

@pytest.mark.asyncio
async def test_file_attachment_retries_only_explicit_not_ready(make_adapter, max_api, tmp_path, monkeypatch):
    import asyncio
    inst = make_adapter(extra={'table_as_image': True})
    inst._table_image_dir = tmp_path
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('image-token', 'cards'))
    inst._upload = AsyncMock(return_value='file-token')
    file_attempts = []
    async def no_wait(_):
        pass
    monkeypatch.setattr(asyncio, 'sleep', no_wait)
    def respond(request):
        body = max_api.json_body(request)
        if body.get('attachments', [{}])[0].get('type') != 'file':
            return 200, {'message': {'body': {'mid': 'main'}}}
        file_attempts.append(body)
        if len(file_attempts) < 3:
            return 400, {'code': 'attachment.not.ready'}
        return 200, {'message': {'body': {'mid': 'copy'}}}
    max_api.route('POST', '/messages', json_body=respond)
    source = '| Поле |\n|---|\n| ' + ('Я' * 33000) + ' |'
    result = await inst.send('user:1', '<!-- max-table:cards -->\n' + source)
    assert result.success and len(file_attempts) == 3
    assert not list(tmp_path.iterdir())

@pytest.mark.asyncio
async def test_copy_does_not_request_link_preview(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    assert (await inst.send('user:1', '<!-- max-table:cards -->\n' + LINES)).success
    requests = max_api.calls('POST', '/messages')
    assert len(requests) == 1
    assert max_api.params(requests[0])['disable_link_preview'] == 'true'

@pytest.mark.asyncio
async def test_long_compound_emoji_copy_uses_file_without_splitting(make_adapter, max_api, tmp_path):
    from pathlib import Path
    inst = make_adapter(extra={'table_as_image': True})
    inst._table_image_dir = tmp_path
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('image-token', 'cards'))
    captured = []
    async def upload(path, media_type):
        assert media_type == 'file'
        captured.append(Path(path).read_text(encoding='utf-8'))
        return 'file-token'
    inst._upload = upload
    value = '👨‍👩‍👧‍👦' * 700
    assert (await inst.send('user:1', '<!-- max-table:cards -->\n| Поле |\n|---|\n| ' + value + ' |')).success
    assert captured == ['Поле: ' + value]
    bodies = [max_api.json_body(c) for c in max_api.calls('POST', '/messages')]
    assert len(bodies) == 2 and bodies[1]['attachments'][0]['type'] == 'file'

@pytest.mark.asyncio
async def test_copy_replies_to_its_image_message_in_group(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    assert (await inst.send('chat:-100', '**Введение**\n<!-- max-table:cards -->\n' + LINES)).success
    requests = max_api.calls('POST', '/messages')
    assert max_api.params(requests[1])['chat_id'] == '-100'
    assert max_api.json_body(requests[1])['link'] == {'type': 'REPLY', 'mid': 'mid.bot.1'}

@pytest.mark.asyncio
async def test_user_example_and_windows_footer_share_one_message(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    text = ('<!-- max-table:cards -->\n| Товар | Количество |\n|---|---|\n'
            '| Товар А | 2 шт. |\n| Товар Б | 3 шт. |\n\ngpt-6-luna · 13% · D:\\!Projects')
    assert (await inst.send('user:1', text)).success
    bodies = [max_api.json_body(req) for req in max_api.calls('POST', '/messages')]
    assert len(bodies) == 1 and 'format' not in bodies[0]
    assert bodies[0]['text'] == ('📋 список\n\nТовар: Товар А\nКоличество: 2 шт.\n\n'
                                  'Товар: Товар Б\nКоличество: 3 шт.\n\ngpt-6-luna · 13% · D:\\!Projects')
    assert bodies[0]['attachments'][0]['type'] == 'image'

@pytest.mark.asyncio
async def test_existing_formatted_prose_uses_separate_copy(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    assert (await inst.send('user:1', '**Важное**\n<!-- max-table:cards -->\n' + LINES)).success
    bodies = [max_api.json_body(req) for req in max_api.calls('POST', '/messages')]
    assert len(bodies) == 2 and bodies[0]['format'] == 'markdown'
    assert '**Важное**' in bodies[0]['text'] and 'Товар: Товар А' not in bodies[0]['text']
    assert bodies[1]['text'] == 'Товар: Товар А\nКоличество: 2 шт.' and 'format' not in bodies[1]

@pytest.mark.asyncio
@pytest.mark.parametrize('over', [0, 1])
async def test_single_message_boundary_does_not_duplicate_copy(make_adapter, max_api, over):
    import adapter
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    base = '📋 список\n\nПоле: '
    value = 'Я' * (adapter.OUTBOUND_CHUNK_LIMIT - len(base.encode('utf-16-le')) // 2 + over)
    source = '<!-- max-table:cards -->\n| Поле |\n|---|\n| ' + value + ' |'
    assert (await inst.send('user:1', source)).success
    bodies = [max_api.json_body(req) for req in max_api.calls('POST', '/messages')]
    assert len(bodies) == 1 + over
    assert sum(body['text'].count(value) for body in bodies) == 1
    assert bodies[0]['attachments'][0]['type'] == 'image'

@pytest.mark.asyncio
async def test_utf16_boundary_uses_separate_copy(make_adapter, max_api):
    import adapter
    inst = make_adapter(extra={'table_as_image': True})
    inst._render_table_as_image = AsyncMock(return_value=table_renderer.TableImageToken('token', 'cards'))
    value = '😀' * (adapter.OUTBOUND_CHUNK_LIMIT // 2 + 10)
    assert (await inst.send('user:1', '<!-- max-table:cards -->\n| Поле |\n|---|\n| ' + value + ' |')).success
    bodies = [max_api.json_body(req) for req in max_api.calls('POST', '/messages')]
    assert len(bodies) == 2 and bodies[1]['text'] == 'Поле: ' + value

@pytest.mark.asyncio
async def test_failed_table_image_preserves_original_source_as_plain_text(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True, 'table_layout': 'table'})
    inst._render_table_as_image = AsyncMock(return_value=None)
    source = '| Поле | Значение |\n|---|---|\n| Цена 📊 | <10 & 5> |\n| Путь | а \\| б |'
    result = await inst.send('user:1', source)
    assert result.success
    bodies = [max_api.json_body(call) for call in max_api.calls('POST', '/messages')]
    assert len(bodies) == 1 and 'format' not in bodies[0] and 'attachments' not in bodies[0]
    assert bodies[0]['text'] == '📊 таблица\n\n' + source

def test_tabbed_markdown_separator_is_not_emitted_as_data():
    from max.mixins.table_renderer import TableRendererMixin
    lines = ['| A | B |', '|\t---\t| --- |', '| x | y |', '| - | - |']
    rows, ncols = TableRendererMixin._parse_table_rows(lines)
    assert ncols == 2
    assert rows == [['A', 'B'], ['x', 'y'], ['-', '-']]
    assert TableRendererMixin._render_cards_text(lines) == 'A: x\nB: y\n\nA: -\nB: -'
