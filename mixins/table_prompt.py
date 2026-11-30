"""Turn-local instructions for MAX table presentation."""

import re

_TABLE = re.compile(r'таблиц\w*|table\w*', re.IGNORECASE)
_CARDS = re.compile(r'карточ\w*|cards?', re.IGNORECASE)
_LIST = re.compile(r'спис(?:ок|ка|ку|ком|ке|ки|ков|ками)\b', re.IGNORECASE)
_NEGATION = re.compile(r'(?:не|без|никаких|никакой|no|not|without)\s+(?:(?:показывай|покажи|делай|делать|делайте|выводи|show|use)\s+)?(?:в\s+(?:виде|форме)\s+)?$', re.IGNORECASE)
_REQUEST = re.compile(r'сдела|покаж|показыв|вывед|оформи|представ|отобраз|хочу|прошу|нужн|использ|только|классическ|теперь|можно|давай|лучше|вместо|give|show|render|make|display|format|as\s+(?:a\s+)?', re.IGNORECASE)


def table_prompt_context(**kwargs):
    if str(kwargs.get('platform', '')).lower() != 'max':
        return None
    message = kwargs.get('user_message')
    if isinstance(message, list):
        message = '\n'.join(
            item['text'] for item in message
            if isinstance(item, dict) and item.get('type') == 'text'
            and isinstance(item.get('text'), str)
        )
    if not isinstance(message, str):
        return None
    # Quoted examples are data, not a request to change layout.
    text = re.sub(r'```[\s\S]*?```|`[^`]*`|(?m:^\s*>.*$)', ' ', message)
    correction = bool(re.search(r'это\s+таблиц\w*\s*[,;:]?\s*(?:а|но)\s+не\s+спис', text, re.IGNORECASE))
    lists = list(_LIST.finditer(text))
    if not _REQUEST.search(text) and not correction:
        return None
    tables = list(_TABLE.finditer(text))
    cards = list(_CARDS.finditer(text))
    list_layout = bool(lists and (tables or correction or re.search(
        r'списком|в\s+виде\s+списка|список\s*[.!?]*\s*$', text, re.IGNORECASE)))
    if not tables and not cards and not list_layout:
        return None
    # A bare request about bank/payment cards is not a table layout request.
    if cards and not tables and re.search(r'банк|плат[её]жн|кредит|bank|payment|credit', text, re.IGNORECASE):
        return None

    def positive(matches):
        return any(not _NEGATION.search(text[max(0, m.start() - 30):m.start()]) for m in matches)

    want_table = positive(tables)
    want_cards = positive(cards) or (list_layout and positive(lists))
    if correction:
        want_table, want_cards = False, True
    mode = 'table' if want_table and not want_cards else 'cards' if want_cards and not want_table else None
    context = ('Если ответ содержит таблицу данных, сохрани все столбцы и значения; '
               'выведи её обычной Markdown-таблицей со строкой |---|, без блока кода и псевдографики. ')
    if list_layout:
        context += ('В контексте отображения табличных данных «список» означает изображение карточек: '
                    'каждая строка становится карточкой; не заменяй её обычным текстовым перечнем. '
                    'Для обычных нетабличных списков отвечай как обычно. ')
    if mode:
        context += (f'Непосредственно перед таблицей выведи отдельной строкой '
                    f'<!-- max-table:{mode} -->. Это служебная отметка оформления для плагина.')
    return {'context': context}
