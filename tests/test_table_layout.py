"""Contract tests for the isolated HTML table/card layout builder."""

import re

from max.mixins.table_layout import build_table_html, select_layout


def _declared_widths(document: str) -> list[int]:
    return [int(value) for value in re.findall(r'<col style="width:(\d+)px">', document)]


def test_auto_keeps_short_six_column_data_as_compact_table():
    rows = [
        ["№", "Город", "День", "Время", "Мест", "Статус"],
        [1, "Казань", "Пн", "08:15", 2, "Свободно"],
        [2, "Тула", "Вт", "19:40", 0, "Нет мест"],
    ]

    assert select_layout(rows, 6) == "table"
    document = build_table_html(rows, 6)
    widths = _declared_widths(document)
    assert 'data-layout="table"' in document
    assert len(widths) == 6
    assert sum(widths) <= 656
    assert "padding:12px" in document  # content width plus wrapper = at most 680 px
    assert max(widths) < 340
    assert ">0</td>" in document
    assert "Казань" in document and "Свободно" in document


def test_auto_uses_cards_for_few_records_with_multiple_long_text_columns():
    rows = [
        ["Задача", "Комментарий", "Следующий шаг", "Владелец"],
        ["Доставка", "Курьер позвонит за 15 минут; оставить коробку у консьержа, если получателя нет дома.", "Позвонить получателю и подтвердить время получения.", "Анна"],
        ["Возврат", "Вложить чек и указать номер заказа на внешней стороне упаковки.", "Проверить комплектность возврата до конца недели.", "Денис"],
    ]

    assert select_layout(rows, 4) == "cards"
    document = build_table_html(rows, 4)
    assert 'data-layout="cards"' in document
    assert document.count('class="card"') == 2
    for value in ("Задача", "Комментарий", "Следующий шаг", "Владелец", "Доставка", "Анна", "Возврат", "Денис"):
        assert value in document
    assert "консьержа" in document and "внешней стороне" in document
    assert "field long" in document
    assert "max-width:396px" in document


def test_auto_keeps_table_for_repeated_long_values_in_only_one_column():
    rows = [["Задача", "Описание", "Кто"],
            ["А", "Подробное описание решения задачи для пользователя " * 3, "Анна"],
            ["Б", "Другое подробное описание решения и следующие шаги " * 3, "Илья"]]
    assert select_layout(rows, 3, "auto") == "table"


def test_only_numeric_amounts_are_right_aligned():
    rows = [["Дата", "Сумма", "Телефон"],
            ["09.11.2026", "₽ 129 990,00", "+7 900 123-45-67"],
            ["10.11.2026", "₽ 3 499,50", "—"]]
    document = build_table_html(rows, 3, "table")
    assert '<th class="numeric">Сумма</th>' in document
    assert '<th>Дата</th>' in document and '<th>Телефон</th>' in document
    assert '<td class="numeric">₽ 129 990,00</td>' in document


def test_explicit_layout_overrides_auto_and_invalid_mode_falls_back():
    rows = [["Name", "Description"], ["A", "A long description " * 5], ["B", "Another long description " * 5]]

    assert select_layout(rows, 2, "table") == "table"
    assert 'data-layout="table"' in build_table_html(rows, 2, "table")
    assert select_layout([["A", "B"], ["1", "2"]], 2, "cards") == "cards"
    assert 'data-layout="table"' in build_table_html([["A", "B"], ["1", "2"]], 2, "invalid")


def test_html_is_escaped_while_markdown_emoji_and_placeholders_are_preserved():
    rows = [
        ["Name", "Status", "Note", "Empty", "Number"],
        ["<img src=x onerror=alert(1)>", "✅ **Готово**", "*важно* `code` & text", "", 0],
    ]

    document = build_table_html(rows, 5, "table")
    assert "&lt;img src=x onerror=alert(1)&gt;" in document
    assert "<img src=x" not in document
    assert '<span class="ok">✅ <b>Готово</b></span>' in document
    assert "<i>важно</i>" in document and "<code>code</code>" in document
    assert "&amp; text" in document
    assert "пусто" in document and ">0</td>" in document


def test_table_widths_stay_bounded_and_long_unbroken_values_wrap():
    rows = [[f"H{i}" for i in range(24)], ["X" * 200 for _ in range(24)]]
    document = build_table_html(rows, 24, "table")
    widths = _declared_widths(document)

    assert len(widths) == 24
    assert sum(widths) <= 656
    assert 'overflow-wrap:anywhere' in document
    assert "X" * 200 in document


def test_short_or_empty_records_still_emit_header_and_placeholder_cells():
    rows = [["A", "B", "C"], ["value"], ["", "second", None]]
    document = build_table_html(rows, 3, "table")

    assert document.count("<th>") == 3
    assert document.count("<tr>") == 3  # one header plus two source records
    assert "value" in document and "second" in document
    assert document.count("пусто") >= 3


def test_rows_wider_than_ncols_keep_every_source_cell_without_overflow():
    rows = [["A", "B"], ["one", "two", "extra", "wide-value" * 20]]
    document = build_table_html(rows, 2, "table")
    widths = _declared_widths(document)

    assert len(widths) == 4
    assert "extra" in document and "wide-value" * 20 in document
    assert sum(widths) <= 656
    assert "overflow-wrap:anywhere" in document


def test_card_long_field_uses_full_width_below_its_label():
    rows = [["Task", "Comment", "Action"], ["A", "A detailed note " * 12, "Follow up " * 8]]
    document = build_table_html(rows, 3, "cards")

    assert 'data-layout="cards"' in document
    assert 'class="field long"' in document
    assert ".field.long{grid-template-columns:minmax(0,1fr);gap:3px}" in document


def test_cards_keep_headers_when_no_data_rows_exist():
    document = build_table_html([["Товар", "Цена", "Статус"]], 3, "cards")
    assert 'data-layout="cards"' in document
    assert all(value in document for value in ("Товар", "Цена", "Статус"))
    assert "Нет строк данных" in document
