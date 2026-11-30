"""Content-aware HTML layouts for rendered Markdown tables.

The input follows the table renderer's existing convention: ``rows[0]`` holds
the headers and subsequent rows hold data. This module is intentionally
standalone so the experimental renderer can adopt it without changing parsing.
"""

from __future__ import annotations

import html
import math
import re
import unicodedata
from collections.abc import Sequence
from typing import Literal

Layout = Literal["table", "cards"]
Mode = Literal["auto", "table", "cards"]

MAX_WIDTH_PX = 656  # 680 px total after the 12 px wrapper padding on both sides.
MAX_TOTAL_WIDTH_PX = 680
MAX_CARD_WIDTH_PX = 396  # 420 px total including wrapper padding.
MAX_COLUMN_PX = 340
MIN_COLUMN_PX = 48


def _value(value: object) -> str:
    """Convert a cell to display text while retaining zero and other scalars."""
    text = "" if value is None else str(value)
    return text if text.strip() else "пусто"


def _plain(text: str) -> str:
    return re.sub(r"(`|\*\*)", "", text).replace("*", "")


def _width_units(text: str) -> float:
    """Approximate text width with a Unicode-aware, font-independent measure."""
    width = 0.0
    for char in _plain(text):
        if char.isspace():
            width += 0.42
        elif unicodedata.east_asian_width(char) in {"W", "F"} or ord(char) >= 0x1F000:
            width += 1.8
        else:
            width += 1.0
    return width


def _shape(rows: Sequence[Sequence[object]], ncols: int) -> tuple[list[str], list[list[str]]]:
    if not rows:
        return [], []
    # Preserve extra row cells as well as padding short rows. A mismatched
    # caller-supplied column count must never silently clip source content.
    effective_ncols = max(ncols, *(len(row) for row in rows))
    if effective_ncols < 1:
        return [], []
    headers = [_value(rows[0][i]) if i < len(rows[0]) else "пусто" for i in range(effective_ncols)]
    data = [
        [_value(row[i]) if i < len(row) else "пусто" for i in range(effective_ncols)]
        for row in rows[1:]
    ]
    return headers, data


def _normalize_mode(mode: str) -> Mode:
    candidate = str(mode).strip().lower()
    return candidate if candidate in {"auto", "table", "cards"} else "auto"  # type: ignore[return-value]


def select_layout(
    rows: Sequence[Sequence[object]], ncols: int, mode: str = "auto"
) -> Layout:
    """Resolve an explicit layout or conservatively choose one from content.

    Auto keeps tables for short, dense data even when there are many columns.
    Cards require at most five records and wrapping across multiple columns.
    """
    normalized = _normalize_mode(mode)
    if normalized != "auto":
        return normalized

    headers, data = _shape(rows, ncols)
    if not data or len(data) > 5 or len(headers) < 2:
        return "table"

    # Estimate line wrapping after compact table widths have been allocated.
    # This considers the actual per-column space instead of a raw string limit.
    widths = _column_widths(headers, data)
    wrapped = [
        ci
        for row in data
        for ci, value in enumerate(row)
        if _expected_lines(value, max(24, widths[ci] - 20)) >= 2
    ]
    if len(wrapped) >= 2 and len(set(wrapped)) >= 2:
        return "cards"
    return "table"


def _expected_lines(text: str, available_px: int) -> int:
    """Estimate soft-wrapped lines with word wrapping and long-token breaks."""
    available_units = max(1.0, available_px / 9.6)
    total_lines = 0
    for paragraph in text.splitlines() or [""]:
        lines = 1
        used = 0.0
        for word in paragraph.split():
            word_units = _width_units(word)
            if used and used + 0.42 + word_units <= available_units:
                used += 0.42 + word_units
            elif used:
                extra = max(1, math.ceil(word_units / available_units))
                lines += extra
                used = word_units % available_units
            elif word_units > available_units:
                extra = math.ceil(word_units / available_units)
                lines += extra - 1
                used = word_units % available_units
            else:
                used = word_units
        total_lines += lines
    return max(1, total_lines)


def _column_widths(headers: list[str], data: list[list[str]]) -> list[int]:
    if not headers:
        return []
    desired: list[float] = []
    minimum: list[float] = []
    for ci, header in enumerate(headers):
        values = [header] + [row[ci] for row in data]
        # Reserve room for the actual font, borders, and cell padding. A lower
        # character estimate split short Cyrillic headings and money values.
        natural = max((_width_units(v) * 9.6 + 36 for v in values), default=MIN_COLUMN_PX)
        desired.append(max(MIN_COLUMN_PX, min(MAX_COLUMN_PX, natural)))
        words = [word for value in values for word in value.split()]
        longest = max((_width_units(word) * 9.6 for word in words), default=0)
        minimum.append(max(MIN_COLUMN_PX, min(desired[-1], longest + 36, 150)))

    # With very many columns, even nominal minimums may exceed the document
    # width. Lower the floors proportionally so the result remains bounded.
    if sum(minimum) > MAX_WIDTH_PX:
        floor = MAX_WIDTH_PX / len(minimum)
        minimum = [floor] * len(minimum)
        desired = [max(floor, width) for width in desired]

    excess = max(0.0, sum(desired) - MAX_WIDTH_PX)
    while excess > 0.01:
        rooms = [max(0.0, width - floor) for width, floor in zip(desired, minimum)]
        room_total = sum(rooms)
        if room_total <= 0:
            break
        take = min(excess, room_total)
        desired = [width - take * room / room_total for width, room in zip(desired, rooms)]
        excess -= take
    widths = [max(1, math.floor(width)) for width in desired]
    # Rounding may add a few pixels; remove them from the widest columns.
    while sum(widths) > MAX_WIDTH_PX:
        widest = max(range(len(widths)), key=widths.__getitem__)
        if widths[widest] <= 1:
            break
        widths[widest] -= 1
    return widths


def _inline_html(text: str) -> str:
    """Escape text and retain the inline Markdown supported by the table view."""
    def escape(value: str) -> str:
        return html.escape(value, quote=True).replace("\n", "<br>")

    pieces: list[str] = []
    pattern = re.compile(r"(\*\*.+?\*\*|`[^`]+`|(?<!\*)\*[^*\n]+?\*(?!\*))")
    pos = 0
    for match in pattern.finditer(text):
        pieces.append(escape(text[pos:match.start()]))
        token = match.group(0)
        if token.startswith("**"):
            pieces.append(f"<b>{escape(token[2:-2])}</b>")
        elif token.startswith("`"):
            pieces.append(f"<code>{escape(token[1:-1])}</code>")
        else:
            pieces.append(f"<i>{escape(token[1:-1])}</i>")
        pos = match.end()
    pieces.append(escape(text[pos:]))
    return "".join(pieces)


def _numeric_column(values: list[str]) -> bool:
    """Align plain quantities and amounts, not dates, IDs or phone numbers."""
    meaningful = [v.strip() for v in values if v.strip() not in {"", "пусто", "—", "-"}]
    pattern = r"[+-]?(?:₽\s*)?(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,]\d+)?\s*[%₽]?"
    return bool(meaningful) and all(re.fullmatch(pattern, value) for value in meaningful)


def _cell_html(text: str) -> str:
    substitutions = {
        "[OK]": "✅", "[ERR]": "❌", "[WARN]": "⚠", "[WAIT]": "⏳",
        "[SCHED]": "🔔", "[CRIT]": "🚨", "[GOOD]": "✅", "[MID]": "⚠",
    }
    for source, target in substitutions.items():
        text = text.replace(source, target)
    normalized = text.replace("\ufe0f", "").replace("\ufe0e", "")
    for glyph, css_class in (("✅", "ok"), ("❌", "err"), ("⚠", "warn"),
                             ("🔴", "err"), ("🟢", "ok"), ("🟡", "warn"),
                             ("⏳", "wait"), ("🔔", "wait"), ("🚨", "err")):
        if normalized.strip() == glyph or normalized.strip().startswith(glyph + " "):
            return f'<span class="{css_class}">{_inline_html(text)}</span>'
    return _inline_html(text)


_CSS = """
*{box-sizing:border-box}body{margin:0;padding:0;background:#fff;color:#0f172a;
font-family:Inter,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;-webkit-font-smoothing:antialiased}
.wrap{display:inline-block;padding:12px;max-width:100%}
table{border-collapse:separate;border-spacing:0;table-layout:fixed;width:auto;max-width:100%;font-size:16px;line-height:1.4;border:1px solid #cbd6e0;border-radius:8px;overflow:hidden}
th{background:#eaf0f5;color:#233a50;font-size:14px;font-weight:700;text-align:left;padding:10px 9px;
border-bottom:1px solid #cbd6e0;overflow-wrap:anywhere;vertical-align:top}
td{padding:11px 9px;border-bottom:1px solid #e2e8ee;vertical-align:top;
overflow-wrap:anywhere;word-break:normal;white-space:normal}
th+th,td+td{border-left:1px solid #e3e9ef}tbody tr:last-child td{border-bottom:0}
.numeric{text-align:right;font-variant-numeric:tabular-nums}
tbody tr:nth-child(odd){background:#fff}tbody tr:nth-child(even){background:#f8fafc}
code{font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;font-size:12.5px;
background:#eef2f7;padding:1px 4px;border-radius:3px}b{font-weight:700}i{font-style:italic}
.ok{color:#087344;font-weight:600}.err{color:#b42318;font-weight:600}
.warn{color:#9a4400;font-weight:600}.wait{color:#1d539e;font-weight:600}
.cards{display:grid;gap:10px;width:max-content;max-width:396px}
.card{border:1px solid #cbd5e1;border-radius:8px;overflow:hidden;background:#fff}
.card-title{min-width:0;overflow-wrap:anywhere;word-break:normal;padding:12px 12px 6px;background:#fff;color:#172638;font-size:16px;font-weight:700}
.card-label{color:#445a70;font-size:13px;font-weight:500}
.field{display:grid;grid-template-columns:minmax(92px,34%) minmax(0,1fr);gap:10px;
padding:7px 12px;font-size:16px;line-height:1.4;overflow-wrap:anywhere;word-break:normal}
.field.long{grid-template-columns:minmax(0,1fr);gap:3px}
.card:nth-child(even),.card:nth-child(even) .card-title{background:#f8fafc}.label{color:#445a70;font-size:14px;font-weight:500}
"""


def build_table_html(
    rows: Sequence[Sequence[object]], ncols: int, mode: str = "auto"
) -> str:
    """Build a safe, content-sized HTML document for a table or record cards."""
    headers, data = _shape(rows, ncols)
    layout = select_layout(rows, ncols, mode)
    if not headers:
        body = '<div class="wrap" data-layout="table"></div>'
    elif layout == "cards":
        cards = []
        if not data:
            # Keep all column names visible for a valid header-only table.
            labels = " · ".join(_cell_html(header) for header in headers)
            cards.append(f'<article class="card"><div class="card-title">{labels}</div>'
                         '<div class="field">Нет строк данных</div></article>')
        for row_index, row in enumerate(data):
            title = f'<span class="card-label">{_cell_html(headers[0])}</span>: {_cell_html(row[0])}'
            fields = "".join(
                f'<div class="field{" long" if _expected_lines(value, MAX_CARD_WIDTH_PX - 20) >= 2 else ""}">'
                f'<span class="label">{_cell_html(headers[ci])}</span>'
                f'<span>{_cell_html(value)}</span></div>'
                for ci, value in enumerate(row[1:], start=1)
            )
            cards.append(f'<article class="card" data-row="{row_index}">'
                         f'<div class="card-title">{title}</div>{fields}</article>')
        body = f'<main class="wrap" data-layout="cards"><div class="cards">{"".join(cards)}</div></main>'
    else:
        widths = _column_widths(headers, data)
        colgroup = "".join(f'<col style="width:{width}px">' for width in widths)
        numeric = [_numeric_column([row[ci] for row in data]) for ci in range(len(headers))]
        def render_cell(tag: str, value: str, is_numeric: bool) -> str:
            attrs = ' class="numeric"' if is_numeric else ""
            return f"<{tag}{attrs}>{_cell_html(value)}</{tag}>"

        head = "".join(render_cell("th", value, numeric[ci]) for ci, value in enumerate(headers))
        body_rows = "".join(
            "<tr>" + "".join(render_cell("td", value, numeric[ci]) for ci, value in enumerate(row)) + "</tr>"
            for row in data
        )
        table_width = min(MAX_WIDTH_PX, sum(widths))
        body = (f'<main class="wrap" data-layout="table"><table style="width:{table_width}px">'
                f'<colgroup>{colgroup}</colgroup><thead><tr>{head}</tr></thead>'
                f'<tbody>{body_rows}</tbody></table></main>')
    return ('<!doctype html><html lang="ru"><head><meta charset="utf-8">'
            f'<style>{_CSS}</style></head><body>{body}</body></html>')


__all__ = ["build_table_html", "select_layout"]
