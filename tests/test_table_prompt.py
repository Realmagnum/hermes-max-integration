import pytest
from max.mixins.table_prompt import table_prompt_context


def test_instruction_scoped_to_explicit_max_request():
    assert 'max-table:table' in table_prompt_context(platform='max', user_message='Я прошу таблицу с сеткой')['context']
    assert 'max-table:cards' in table_prompt_context(platform='max', user_message='Покажи карточками')['context']
    assert table_prompt_context(platform='telegram', user_message='Прошу таблицу') is None
    assert table_prompt_context(platform='max', user_message='Привет') is None

@pytest.mark.asyncio
async def test_marker_overrides_only_current_image(make_adapter, max_api):
    inst = make_adapter(extra={'table_as_image': True})
    inst._chat_table_layouts = {'user:1': 'cards'}
    layouts = []
    async def render(lines, *, layout=None):
        layouts.append(layout)
        return 'image-token'
    inst._render_table_as_image = render
    result = await inst.send('user:1', '<!-- max-table:table -->\n| A | B |\n|---|---|\n| 1 | 2 |')
    assert result.success and layouts == ['table']
    assert inst._chat_table_layouts['user:1'] == 'cards'

@pytest.mark.parametrize(('message', 'marker'), [
    ('Сделай таблицу', 'table'),
    ('Show this as a table', 'table'),
    ('Не показывай карточками, сделай таблицу', 'table'),
    ('Классическая таблица, не карточки', 'table'),
    ('Никаких карточек, только таблица', 'table'),
    ('Покажи в виде карточек, без таблицы', 'cards'),
    ('Не в виде таблицы', None),
    ('Объясни банковские карточки', None),
    ('Скажи слово cards', None),
    ('> Сделай таблицу\nПривет', None),
])
def test_natural_language_cases(message, marker):
    result = table_prompt_context(platform='max', user_message=message)
    if marker:
        assert result and f'max-table:{marker}' in result['context']
    else:
        assert not result or 'max-table:' not in result['context']

def test_multimodal_message_uses_only_text_parts():
    content = [{'type': 'image_url', 'image_url': {'url': 'https://example.invalid/table'}},
               {'type': 'text', 'text': 'Сделай классическую таблицу'}]
    assert 'max-table:table' in table_prompt_context(platform='max', user_message=content)['context']
    assert table_prompt_context(platform='max', user_message=[content[0]]) is None

@pytest.mark.parametrize(('message','mode'), [
    ('это таблица а не список. есть два варианта отображения табличных данных.', 'cards'),
    ('Покажи список, не таблицу', 'cards'),
    ('Покажи таблицу, не список', 'table'),
    ('Покажи данные списком', 'cards'),
    ('А теперь список', 'cards'),
    ('Теперь таблицей', 'table'),
    ('Покажи таблицу, а не карточками', 'table'),
])
def test_user_switches_tabular_presentation(message, mode):
    context = table_prompt_context(platform='max', user_message=message)['context']
    assert f'max-table:{mode}' in context
    if mode == 'cards' and 'спис' in message:
        assert 'каждая строка становится карточкой' in context

@pytest.mark.parametrize('message', ['Напиши список покупок', 'Перечисли список задач', 'Скажи слово список'])
def test_ordinary_list_is_not_coerced_to_cards(message):
    assert table_prompt_context(platform='max', user_message=message) is None
