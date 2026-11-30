from __future__ import annotations

import logging
import os
import re
import unicodedata
import uuid
from pathlib import Path

from .base import MaxBaseMixin
from .table_cdp import _png_dimensions, render_html_to_png
from .table_layout import build_table_html, select_layout

logger = logging.getLogger(__name__)


class TableImageToken(str):
    """Upload token carrying the layout that actually produced the image."""

    def __new__(cls, token: str, layout: str):
        value = super().__new__(cls, token)
        value.layout = layout
        return value

    def __getnewargs__(self):
        return str(self), self.layout


def _with_layout(token: str | None, layout: str) -> TableImageToken | None:
    return TableImageToken(token, layout) if token else None


def _pillow_can_preserve_text(rows: list[list[str]]) -> bool:
    """Reject values that Pillow's legacy renderer would alter or cannot shape safely."""
    lossy_markers = ('ℹ', '📊', '[OK]', '[ERR]', '[WARN]', '[WAIT]', '[SCHED]', '[CRIT]', '[GOOD]', '[MID]')
    for row in rows:
        for value in row:
            if (any(marker in value for marker in lossy_markers)
                    or '*' in value or '`' in value
                    or re.search(r'\s{2,}', value)):
                return False
            for char in value:
                # The renderer tokenizes whitespace, cannot shape combining
                # sequences reliably, and substitutes emoji/status symbols.
                if (char.isspace() and char != ' ') or unicodedata.category(char)[0] in ('C', 'M'):
                    return False
                if unicodedata.category(char) in ('So', 'Sk'):
                    return False
                if unicodedata.bidirectional(char) in ('R', 'AL', 'AN'):
                    return False
    return True


def _pillow_fonts_cover_text(rows: list[list[str]], fonts: tuple) -> bool:
    """Reject tofu/missing-glyph output, even for an installed fallback font."""
    characters = {char for row in rows for value in row for char in value if char != ' '}
    if len(characters) > 512:
        return False
    try:
        for font in fonts:
            missing = font.getmask('\U0010ffff')
            missing_signature = (missing.size, bytes(missing))
            for char in characters:
                glyph = font.getmask(char)
                if (glyph.size, bytes(glyph)) == missing_signature:
                    return False
    except (OSError, ValueError, UnicodeError, AttributeError):
        return False
    return True


class TableRendererMixin(MaxBaseMixin):
    """Mixin for rendering Markdown tables."""

    @staticmethod
    def _convert_markdown_tables(text: str) -> str:
        """Convert markdown tables to MAX-compatible pipe format with monospace.

        MAX does not support markdown table rendering. This converts:
          | Col1 | Col2 |
          |------|------|
          | v1   | v2   |
        Into a monospace code block with aligned columns, which renders
        correctly on MAX.
        """
        import re

        # Match markdown tables: find blocks of pipe-delimited rows
        # that contain at least one separator row (|---|).
        # Strategy: find consecutive lines starting with |,
        # where at least one is a separator.
        lines = text.split('\n')
        result_lines = []
        i = 0

        while i < len(lines):
            line = lines[i]

            # Check if this line starts a table (starts with |)
            if re.match(r'^\|.+\|', line):
                # Collect consecutive pipe lines
                table_lines = []
                has_separator = False
                while i < len(lines) and re.match(r'^\|.+\|', lines[i]):
                    current = lines[i]
                    table_lines.append(current)
                    if re.match(r'^\|[\s\-:|]+\|$', current):
                        has_separator = True
                    i += 1

                if has_separator and len(table_lines) >= 2:
                    # This is a table — convert it
                    converted = TableRendererMixin._render_table(table_lines)
                    result_lines.append(converted)
                else:
                    # Not a valid table — keep as-is
                    result_lines.extend(table_lines)
            else:
                result_lines.append(line)
                i += 1

        return '\n'.join(result_lines)

    @staticmethod
    def _parse_table_rows(lines: list) -> tuple:
        """Parse pipe-delimited table lines into rows, handling embedded pipes.

        Strategy: use the first data row (typically the header) to determine
        the canonical column count, then rejoin any extra splits so all data
        rows match the header width.
        Returns (rows: list[list[str]], ncols: int).
        """

        raw_rows = []
        separator_seen = False
        for line in lines:
            if not line.strip():
                continue
            if raw_rows and not separator_seen and all(c in '|-:' or c.isspace() for c in line):
                separator_seen = True
                continue
            # Markdown allows escaped pipes inside a cell.  A pipe is a
            # separator only after an even number of consecutive backslashes.
            inner = line.strip()
            inner = inner.removeprefix('|')
            inner = inner.removesuffix('|')
            cells_raw = []
            start = 0
            for i, char in enumerate(inner):
                if char != '|':
                    continue
                backslashes = 0
                while i - backslashes - 1 >= 0 and inner[i - backslashes - 1] == '\\':
                    backslashes += 1
                if backslashes % 2 == 0:
                    cells_raw.append(inner[start:i])
                    start = i + 1
            cells_raw.append(inner[start:])
            cells_raw = [re.sub(r'\\\|', '|', c).strip() for c in cells_raw]
            raw_rows.append(cells_raw)

        if not raw_rows:
            return [], 0

        # Canonical column count = first row's count (should be header)
        ncols = len(raw_rows[0])
        if ncols == 0:
            return [], 0

        # Normalize: if a row has MORE cells than ncols, merge extras into the last cell
        # If a row has FEWER, pad with empty strings
        rows = []
        for r in raw_rows:
            if len(r) == ncols:
                rows.append(r)
            elif len(r) > ncols:
                # Merge excess cells into the last column
                merged = r[:ncols - 1] + [' | '.join(r[ncols - 1:])]
                rows.append(merged)
            else:
                # Pad with empty strings if fewer
                rows.append(r + [''] * (ncols - len(r)))

        return rows, ncols

    @staticmethod
    def _render_cards_text(lines: list) -> str:
        """Produce a copyable, row-by-row representation of card data."""
        rows, ncols = TableRendererMixin._parse_table_rows(lines)
        if not rows or not ncols:
            return ''

        def display(value: str) -> str:
            if not value.strip():
                return 'пусто'
            # Match the card renderer's supported inline formatting, but emit
            # plain text so links and punctuation remain copyable as written.
            pattern = r'(\*\*(.+?)\*\*|`([^`]+)`|(?<!\*)\*([^*\n]+?)\*(?!\*))'
            return re.sub(pattern, lambda m: next(g for g in m.groups()[1:] if g is not None), value)

        headers = [display(value) for value in rows[0]]
        if len(rows) == 1:
            return ' · '.join(headers) + '\nНет строк данных'
        return '\n\n'.join(
            '\n'.join(
                f"{header}: {display(value)}"
                for header, value in zip(headers, row, strict=True)
            )
            for row in rows[1:]
        )

    @staticmethod
    def _sanitize_cell(text: str) -> str:
        """Sanitize cell content: escape HTML brackets, replace problematic chars."""
        t = text.replace('<', '\u2039').replace('>', '\u203a')
        t = t.replace('|', '\u23d0')  # broken bar as visible pipe alternative
        t = t.replace('\n', ' ')
        t = t.replace('\r', '')
        return t

    @staticmethod
    def _truncate_cell(text: str, max_len: int = 38) -> str:
        """Truncate text to max_len with … indicator."""
        if len(text) <= max_len:
            return text
        return text[:max_len - 1] + '…'

    @staticmethod
    def _insert_soft_breaks(text: str, max_span: int = 15) -> str:
        """Insert ZWSP (zero-width space) in long strings without spaces.

        Browsers/MAX can break lines at ZWSP points, solving the overflow
        of URLs, JSON, long numbers without actual truncation.
        Strings that already contain whitespace are returned as-is.
        """
        if ' ' in text or '\t' in text:
            return text
        # Don't bother with short strings
        if len(text) <= max_span:
            return text
        # Insert ZWSP every max_span characters
        parts = []
        for i in range(0, len(text), max_span):
            parts.append(text[i:i + max_span])
        return '\u200b'.join(parts)

    @staticmethod
    def _render_table(lines: list) -> str:
        """Render a list of pipe-delimited lines as a monospace table."""
        rows, ncols = TableRendererMixin._parse_table_rows(lines)
        if not rows or ncols == 0:
            return '\n'.join(lines)

        # Calculate column widths (cap at 38 chars for mobile)
        widths = [3] * ncols  # minimum width
        for row in rows:
            for i, cell in enumerate(row):
                if i < ncols:
                    safe = TableRendererMixin._sanitize_cell(cell)
                    widths[i] = max(widths[i], min(len(safe), 38))

        # Build formatted table.
        # MAX supports inline `code` for monospace. Each line is its own
        # inline code span — no newlines inside, so they render correctly.
        sep = '-' * (sum(widths) + 3 * ncols + 1)

        result = ['`' + sep + '`']
        for row in rows:
            padded = []
            for i in range(ncols):
                cell = row[i] if i < len(row) else ''
                safe = TableRendererMixin._sanitize_cell(cell)
                # Insert soft breaks for long unbroken strings instead of truncating
                display = TableRendererMixin._insert_soft_breaks(safe, 15)
                padded.append(display.ljust(widths[i]))
            result.append('`| ' + ' | '.join(padded) + ' |`')
        result.append('`' + sep + '`')
        return '\n'.join(result)

    # ─────────────────────────────────────────────────────────────────────
    # HTML→PNG rendering (variant A: table-layout:fixed + explicit widths)
    # Preferred renderer. Falls back to Pillow if playwright/Chromium is absent.
    # ─────────────────────────────────────────────────────────────────────

    @staticmethod
    def _sanitize_html(value: str) -> str:
        """HTML-escape cell text so it renders literally."""
        import html as _html
        return _html.escape(value, quote=True)

    @staticmethod
    def _markdown_to_html(text: str) -> str:
        """Convert a cell with inline markdown into HTML.

        Supports **bold**, *italic* and `code` inline markers. Everything else is
        HTML-escaped so it renders literally (safe against injection). Emoji pass
        through untouched and render natively in the browser.
        """
        import html as _html
        import re as _re

        # Escape first, then add tags around escaped content. To keep the markers
        # recognizable we split on the markdown patterns BEFORE escaping inner text.
        out, pos = [], 0
        pattern = _re.compile(r"(\*\*.+?\*\*|`[^`]+`|(?<!\*)\*[^*\n]+?\*(?!\*))")
        for m in pattern.finditer(text):
            out.append(_html.escape(text[pos:m.start()], quote=True))
            token = m.group(1)
            if token.startswith("**") and token.endswith("**"):
                out.append(f"<b>{_html.escape(token[2:-2])}</b>")
            elif token.startswith("`") and token.endswith("`"):
                out.append(f"<code>{_html.escape(token[1:-1])}</code>")
            else:  # *italic*
                out.append(f"<i>{_html.escape(token[1:-1])}</i>")
            pos = m.end()
        out.append(_html.escape(text[pos:], quote=True))
        return "".join(out)

    @staticmethod
    def _rich_cell_html(text: str) -> str:
        """Wrap status/symbol cells in colored spans and normalize pseudo-statuses.

        Recognizes the same semantic tokens the legacy Pillow renderer did
        (✅ ❌ ⚠ ⏳ 🔴 🟢 🟡 and [OK]/[ERR]/[WARN]/[WAIT]/[SCHED]/[CRIT]) but
        keeps real emoji intact so the browser draws them in full color.
        Returns HTML already escaped + marked.
        """
        # 1) Text pseudo-status tokens → real glyphs (kept as plain text)
        text = text.replace("[OK]", "✅").replace("[ERR]", "❌").replace("[WARN]", "⚠")
        text = text.replace("[WAIT]", "⏳").replace("[SCHED]", "🔔").replace("[CRIT]", "🚨")
        text = text.replace("[GOOD]", "✅").replace("[MID]", "⚠")

        # 2) Map emoji → (glyph, color-class). Strip variation selectors first.
        text = text.replace("\ufe0f", "").replace("\ufe0e", "")
        status_map = [
            ("✅", "ok"), ("❌", "err"), ("⚠", "warn"),
            ("🔴", "err"), ("🟢", "ok"), ("🟡", "warn"),
            ("⏳", "wait"), ("🔔", "wait"), ("🚨", "err"),
        ]
        # whole-cell status detection: if the trimmed cell IS a status glyph
        stripped = text.strip()
        matched = None
        for glyph, cls in status_map:
            if stripped == glyph or stripped.startswith(glyph + " "):
                matched = (glyph, cls)
                break
        # Render: markdown→HTML for any surrounding text; if a status glyph is
        # present, wrap the whole cell in the matching colored span.
        html_body = TableRendererMixin._markdown_to_html(text)
        if matched and matched[1]:
            return f'<span class="{matched[1]}">{html_body}</span>'
        return html_body

    @classmethod
    def _build_table_html(cls, rows: list, ncols: int) -> str:
        """Build an HTML document with a clean table using table-layout:fixed.

        Variant A: explicit column widths (percent) computed from the data so
        short columns (number/status/address) keep their size and don't get
        squeezed by wide text columns. Inline markdown styles, native emoji and
        status colors render in the browser.
        """
        # ── Column width distribution ────────────────────────────────
        # Heuristic: cap displayed text length per column; short columns get
        # small %, the widest-text column gets the remainder.
        col_max_len = []
        for ci in range(ncols):
            mx = 0
            for ri, row in enumerate(rows):
                cell = row[ci] if ci < len(row) else ""
                # strip common markdown markers to gauge real length
                plain = cell.replace("**", "").replace("`", "").replace("*", "")
                mx = max(mx, len(plain))
            col_max_len.append(mx)

        total_len = sum(col_max_len) or 1
        fixed_share = 0.10  # base % per column regardless
        widths_pct = []
        for mx in col_max_len:
            w = fixed_share + (mx / total_len) * (1.0 - fixed_share * ncols)
            widths_pct.append(w)

        # Normalize to 100%
        total_pct = sum(widths_pct)
        widths_pct = [w / total_pct * 100.0 for w in widths_pct]

        colhead_styles = []
        for ci in range(ncols):
            pct = widths_pct[ci]
            style = f"width:{pct:.1f}%"
            # Very short cells (status/numbers) → don't wrap unnecessarily
            if col_max_len[ci] <= 10:
                style += "; white-space:nowrap"
            colhead_styles.append(style)

        th_rows = "".join(
            f"<th style='{colhead_styles[ci]}'>{cls._rich_cell_html(rows[0][ci])}</th>"
            for ci in range(ncols)
        )
        body_rows = []
        for ri in range(1, len(rows)):
            tds = []
            for ci in range(ncols):
                val = rows[ri][ci] if ci < len(rows[ri]) else ""
                tds.append(f"<td>{cls._rich_cell_html(val)}</td>")
            body_rows.append("<tr>" + "".join(tds) + "</tr>")

        return f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin:0; padding:0; background:#ffffff; -webkit-font-smoothing:antialiased; }}
  .wrap {{ display:inline-block; padding:12px; }}
  table {{
    border-collapse: collapse; width:100%; table-layout:fixed; max-width:820px;
    font-family: "Inter","SF Pro Text",-apple-system,"Segoe UI",Roboto,Arial,sans-serif;
    font-size: 14px; line-height:1.45; color:#0f172a;
  }}
  thead th {{
    background:#1e293b; color:#ffffff; font-weight:600; text-align:left;
    padding:9px 12px; border:2px solid #94a3b8; overflow:hidden;
  }}
  tbody td {{
    padding:8px 12px; border:1px solid #e2e8f0; vertical-align:top;
    overflow-wrap:break-word; word-break:break-word;
  }}
  tbody tr:nth-child(odd) {{ background:#ffffff; }}
  tbody tr:nth-child(even) {{ background:#f1f5f9; }}
  code {{ font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace; font-size:12.5px; background:#eef2f7; padding:1px 4px; border-radius:3px; }}
  b {{ font-weight:700; }}
  i {{ font-style:italic; }}
  .ok   {{ color:#16a34a; font-weight:600; }}
  .err  {{ color:#dc2626; font-weight:600; }}
  .warn {{ color:#ea580c; font-weight:600; }}
  .wait {{ color:#3b82f6; font-weight:600; }}
</style></head><body><div class="wrap">
<table>
  <thead><tr>{th_rows}</tr></thead>
  <tbody>{''.join(body_rows)}</tbody>
</table>
</div></body></html>"""

    def _table_cache_path(self, table_lines: list, engine: str) -> Path:
        """Content-addressed PNG path for a renderer engine.

        Engine and layout are included in the caller's key so different
        layouts and fallback images never reuse one another's cached PNG.
        """
        import hashlib

        digest = hashlib.md5(
            f"{engine}:v4:{table_lines}".encode(), usedforsecurity=False
        ).hexdigest()[:12]
        return self._table_image_dir / f"table_{digest}.png"

    async def _render_table_as_image(self, table_lines: list, *, layout: str | None = None) -> str | None:
        """Render a requested layout with isolated CDP; fall back to Pillow."""
        rows, ncols = TableRendererMixin._parse_table_rows(table_lines)
        if not rows or ncols == 0:
            return None
        if len(rows) > 500 or ncols > 50 or sum(map(len, table_lines)) > 1_000_000:
            logger.warning("MAX: table exceeds image rendering limits; retaining text")
            return None
        requested = layout if layout in {"auto", "table", "cards"} else getattr(self, "_table_layout", "auto")
        selected = select_layout(rows, ncols, requested)
        engine = f"cdp:{requested}:{selected}"
        out_path = self._table_cache_path(table_lines, engine)
        if out_path.exists():
            try:
                if out_path.stat().st_size > 20_000_000:
                    raise ValueError("PNG exceeds cache size limit")
                _png_dimensions(out_path.read_bytes())
                return _with_layout(await self._upload(str(out_path), "image"), selected)
            except (OSError, ValueError):
                logger.warning("MAX: invalid CDP table cache; rendering again")

        html = build_table_html(rows, ncols, selected)
        if await render_html_to_png(html, out_path):
            try:
                token = await self._upload(str(out_path), "image")
                if token:
                    return _with_layout(token, selected)
                logger.warning("MAX: CDP image upload failed")
            except Exception as exc:  # noqa: BLE001
                logger.warning("MAX: CDP image upload failed (%s)", exc)
        else:
            logger.warning("MAX: CDP %s layout unavailable", selected)

        if requested == "cards":
            logger.warning("MAX: explicit cards unavailable; retaining table as text")
            return None
        if not _pillow_can_preserve_text(rows):
            logger.warning("MAX: Pillow cannot preserve table content; retaining source text")
            return None
        logger.warning("MAX: falling back to Pillow table for %s layout", selected)
        out_path = self._table_cache_path(table_lines, f"pillow:{requested}:{selected}")
        if out_path.exists():
            try:
                if out_path.stat().st_size > 20_000_000:
                    raise ValueError("PNG exceeds cache size limit")
                _png_dimensions(out_path.read_bytes())
                return _with_layout(await self._upload(str(out_path), "image"), "table")
            except (OSError, ValueError):
                logger.warning("MAX: invalid Pillow table cache; rendering again")

        def _prepare_cell(val: str) -> tuple:
            """Convert raw cell text to (display_text, color).

            Emoji → Unicode symbols that DejaVu Sans renders properly.
            Markdown styling (**bold**, *italic*, `code`) is preserved
            and rendered at draw time via segment parser.
            Status cells get semantic colors.

            NOTE: MAX may append U+FE0F (emoji VS-16) to emoji chars.
            Normalize by stripping variation selectors first.
            """
            color = None
            text = val.strip()
            # Strip variation selectors so "⚠️" matches as "⚠"
            text = text.replace("\ufe0f", "").replace("\ufe0e", "")

            # Map emoji → clear Unicode symbols with semantic colors
            if "✅" in text:
                text = text.replace("✅", "✓").strip()
                color = "#16a34a"  # green-600
            elif "❌" in text:
                text = text.replace("❌", "✗").strip()
                color = "#dc2626"  # red-600
            elif "⚠" in text:
                text = text.replace("⚠", "⚠").strip()
                color = "#ea580c"  # orange-600
            elif "⏳" in text or "⌛" in text:
                is_scheduled = "schedule" in text.lower()
                text = text.replace("⏳", "▶" if is_scheduled else "◷") \
                           .replace("⌛", "▶" if is_scheduled else "◷").strip()
                color = "#3b82f6" if is_scheduled else "#ca8a04"
            elif "🔴" in text:
                text = text.replace("🔴", "●").strip()
                color = "#dc2626"
            elif "🟢" in text:
                text = text.replace("🟢", "●").strip()
                color = "#16a34a"
            elif "🟡" in text:
                text = text.replace("🟡", "●").strip()
                color = "#ca8a04"

            # Cleanup stray text markers
            text = text.replace("ℹ", "").replace("📊", "")
            text = text.replace("[OK]", "✓").replace("[ERR]", "✗")
            text = text.replace("[WARN]", "⚠").replace("[WAIT]", "◷")
            text = text.replace("[SCHED]", "▶")
            text = text.replace("[CRIT]", "●").replace("[GOOD]", "●").replace("[MID]", "●")

            return text.strip(), color

        cells_info = [[_prepare_cell(c) for c in row] for row in rows]

        try:
            from PIL import Image, ImageDraw, ImageFont
            from wcwidth import wcswidth
        except ImportError:
            logger.warning("MAX: Pillow not installed, cannot render table as image")
            return None

        # ── Layout ────────────────────────────────────────────────────
        CELL_PAD_X = 22
        CELL_PAD_Y = 14
        LINE_WIDTH = 2
        FONT_SIZE = 18
        HEADER_FONT_SIZE = 20

        # ── Font resolution: try multiple locations ──
        # 1) Linux standard path (Debian/Ubuntu dejavu-fonts package)
        # 2) matplotlib-bundled DejaVu (lazy — avoids ImportError if absent)
        # 3) Windows system fonts (Segoe UI + Consolas, ship with Windows)
        # 4) Pillow built-in default (no Cyrillic support)
        _font_candidates = [
            ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
            None,  # placeholder for lazy matplotlib path
            ("C:\\Windows\\Fonts\\segoeui.ttf",
             "C:\\Windows\\Fonts\\segoeuib.ttf",
             "C:\\Windows\\Fonts\\segoeuii.ttf",
             "C:\\Windows\\Fonts\\consola.ttf"),
        ]
        font = font_bold = font_italic = font_code = None
        for candidate in _font_candidates:
            try:
                if candidate is None:
                    # Lazy: only try matplotlib import now
                    import matplotlib as _mpl
                    _mpl_dir = os.path.dirname(_mpl.__file__)
                    candidate = (
                        os.path.join(_mpl_dir, "mpl-data", "fonts", "ttf", "DejaVuSans.ttf"),
                        os.path.join(_mpl_dir, "mpl-data", "fonts", "ttf", "DejaVuSans-Bold.ttf"),
                        os.path.join(_mpl_dir, "mpl-data", "fonts", "ttf", "DejaVuSerif.ttf"),
                        os.path.join(_mpl_dir, "mpl-data", "fonts", "ttf", "DejaVuSansMono.ttf"),
                    )
                font = ImageFont.truetype(candidate[0], FONT_SIZE)
                font_bold = ImageFont.truetype(candidate[1], HEADER_FONT_SIZE)
                font_italic = ImageFont.truetype(candidate[2], FONT_SIZE)
                font_code = ImageFont.truetype(candidate[3], FONT_SIZE - 2)
                break  # all four loaded successfully
            except (OSError, ImportError):
                continue
        if font is None:
            font = ImageFont.load_default()
            font_bold = font
            font_italic = font
            font_code = font

        if not _pillow_fonts_cover_text(rows, (font, font_bold)):
            logger.warning("MAX: Pillow fonts cannot represent table content; retaining source text")
            return None

        from PIL import ImageDraw as _ImageDraw
        _tmp_img = Image.new("RGB", (1, 1))
        _tmp_draw = _ImageDraw.Draw(_tmp_img)

        import re as _md_re

        def _strip_md_plain(text: str) -> str:
            """Strip markdown formatting, return plain text for measurement."""
            t = _md_re.sub(r'\*\*(.+?)\*\*', r'\1', text)
            t = _md_re.sub(r'\*(.+?)\*', r'\1', t)
            t = _md_re.sub(r'`(.+?)`', r'\1', t)
            return t

        def _parse_md_segments(text: str) -> list:
            """Parse inline markdown into [(text, style_key), ...].
            style_key: 'bold', 'italic', 'code', or 'plain'.
            """
            pattern = r'(\*\*.+?\*\*|`.+?`|(?<!\*)\*.+?\*(?!\*))'
            parts = _md_re.split(pattern, text)
            result = []
            for p in parts:
                if not p:
                    continue
                if p.startswith('**') and p.endswith('**'):
                    result.append((p[2:-2], 'bold'))
                elif p.startswith('*') and p.endswith('*') and not p.startswith('**'):
                    result.append((p[1:-1], 'italic'))
                elif p.startswith('`') and p.endswith('`'):
                    result.append((p[1:-1], 'code'))
                else:
                    result.append((p, 'plain'))
            return result

        def _seg_font(style_key: str):
            """Return the font for a given style key."""
            if style_key == 'bold':
                return font_bold
            elif style_key == 'italic':
                return font_italic
            elif style_key == 'code':
                return font_code
            return font

        def _seg_width(text: str, style_key: str) -> int:
            """Measure pixel width of a styled segment."""
            return int(_tmp_draw.textlength(text, font=_seg_font(style_key)))

        def _tokenize_md(text: str) -> list:
            """Split markdown text into [(word, style_key), ...] tokens."""
            tokens = []
            for seg_text, style_key in _parse_md_segments(text):
                for i, w in enumerate(seg_text.split()):
                    tokens.append((w, style_key))
            return tokens

        def _break_word(word: str, sty: str, avail: int) -> list:
            """Break a single word into character-level token lines when it overflows avail."""
            lines = []
            cur = []
            cur_w = 0
            for ch in word:
                cw = _seg_width(ch, sty)
                if cur_w + cw > avail and cur:
                    lines.append(cur)
                    cur = []
                    cur_w = 0
                cur.append((ch, sty))
                cur_w += cw
            if cur:
                lines.append(cur)
            return lines

        def _wrap_md_text(cell_text: str, max_px_width: int) -> list:
            """Soft-wrap markdown text by tokens.
            Returns list of token lists: [[(word, style), ...], ...]
            """
            tokens = _tokenize_md(cell_text)
            if not tokens:
                return [[('', 'plain')]]
            avail = max(10, max_px_width - CELL_PAD_X * 2)
            lines = []
            cur = []
            cur_w = 0
            for word, sty in tokens:
                ww = _seg_width(word, sty)
                if not cur:
                    if ww > avail:
                        broken = _break_word(word, sty, avail)
                        lines.extend(broken[:-1])
                        cur = broken[-1]
                        cur_w = sum(_seg_width(ch, sty) for ch, _ in broken[-1])
                    else:
                        cur = [(word, sty)]
                        cur_w = ww
                elif cur_w + _seg_width(' ', 'plain') + ww <= avail:
                    cur.append((word, sty))
                    cur_w += _seg_width(' ', 'plain') + ww
                else:
                    lines.append(cur)
                    if ww > avail:
                        broken = _break_word(word, sty, avail)
                        lines.extend(broken[:-1])
                        cur = broken[-1]
                        cur_w = sum(_seg_width(ch, sty) for ch, _ in broken[-1])
                    else:
                        cur = [(word, sty)]
                        cur_w = ww
            if cur:
                lines.append(cur)
            return lines if lines else [[('', 'plain')]]

        def _text_px_width(text: str, font: ImageFont.FreeTypeFont) -> int:
            """Get pixel width of text using draw.textlength (Pillow 8+).
            Falls back to wcswidth*0.6 only as last resort."""
            try:
                # Create a temporary draw to measure accurately
                from PIL import ImageDraw
                tmp_img = Image.new("RGB", (1, 1))
                tmp_draw = ImageDraw.Draw(tmp_img)
                return int(tmp_draw.textlength(text, font=font))
            except Exception:  # noqa: BLE001 — measurement fallback chain
                try:
                    raw_width = wcswidth(text)
                    return int(raw_width * 0.6)
                except Exception:  # noqa: BLE001 — last-resort getbbox fallback
                    bbox = font.getbbox(text)
                    return bbox[2] - bbox[0]

        def _get_line_height(this_font: ImageFont.FreeTypeFont) -> int:
            """Get single line height in pixels for a font."""
            try:
                bbox = this_font.getbbox("Ag")
                return bbox[3] - bbox[1]
            except Exception:  # noqa: BLE001 — fallback line height for exotic fonts
                return 18

        line_h = _get_line_height(font)
        line_h_bold = _get_line_height(font_bold)

        # Measure each column width by its widest text in pixels.
        # Header → font_bold, data → font (regular). Cap at 300px.
        data_rows = cells_info[1:]
        header = cells_info[0]

        px_widths = []
        for ci in range(ncols):
            max_px = 0
            for ri, row in enumerate(cells_info):
                if ci < len(row):
                    cell_text = row[ci][0]
                    plain_text = _strip_md_plain(cell_text)
                    this_font = font_bold if ri == 0 else font
                    txt_w = int(_tmp_draw.textlength(plain_text, font=this_font))
                    max_px = max(max_px, txt_w)
            col_w = min(max_px + CELL_PAD_X * 2 + 5, 400)
            px_widths.append(col_w)
        # Cap total width at 1200px for mobile retina
        total_w = sum(px_widths) + LINE_WIDTH * (ncols + 1)
        if total_w > 1200:
            logger.warning("MAX: Pillow table columns cannot fit; retaining source text")
            return None

        # Legacy word breaking inserts spaces between individual characters.
        # Refuse that case rather than silently changing or clipping a value.
        for ri, row in enumerate(cells_info):
            this_font = font_bold if ri == 0 else font
            for ci, (cell_text, _color) in enumerate(row):
                available = max(10, px_widths[ci] - CELL_PAD_X * 2)
                if any(_tmp_draw.textlength(word, font=this_font) > available for word in cell_text.split()):
                    logger.warning("MAX: Pillow cannot wrap a long token safely; retaining source text")
                    return None

        # Calculate row heights with soft-wrap (multi-line support)
        # Also wrap header — it can have long text too

        # Pre-compute wrapped lines for header
        hdr_wrapped = []
        hdr_max_l = 1
        for ci in range(ncols):
            cell_text = header[ci][0] if ci < len(header) else ""
            col_w = px_widths[ci] if ci < len(px_widths) else 100
            wrapped = _wrap_md_text(cell_text, col_w)
            hdr_wrapped.append(wrapped)
            hdr_max_l = max(hdr_max_l, len(wrapped))

        header_h = int(CELL_PAD_Y * 2 + line_h_bold * hdr_max_l)

        # Pre-compute wrapped lines for each data row cell
        wrapped_data = []  # list of lists of lists: [row_index][col_index] = [line_str, ...]
        row_max_lines = []
        for row in data_rows:
            row_wrapped = []
            max_l = 1
            for ci in range(ncols):
                cell_text = row[ci][0] if ci < len(row) else ""
                # Use the column's pixel width for wrapping
                col_w = px_widths[ci] if ci < len(px_widths) else 100
                wrapped = _wrap_md_text(cell_text, col_w)
                row_wrapped.append(wrapped)
                max_l = max(max_l, len(wrapped))
            wrapped_data.append(row_wrapped)
            row_max_lines.append(max_l)

        # Row heights: line count + padding
        row_heights = [int(CELL_PAD_Y * 2 + line_h * ml) for ml in row_max_lines]

        img_h = int(header_h + LINE_WIDTH + sum(row_heights) + LINE_WIDTH + 6)
        if total_w > 16_384 or img_h > 16_384 or total_w * img_h > 40_000_000:
            logger.warning("MAX: Pillow table exceeds image bounds; retaining text")
            return None

        # ── Draw ──────────────────────────────────────────────────────
        img = Image.new("RGB", (total_w, img_h), "#ffffff")
        draw = ImageDraw.Draw(img)

        # Color palette
        HDR_BG = "#1e293b"       # slate-800
        HDR_TEXT = "#ffffff"
        ROW_EVEN = "#ffffff"
        ROW_ODD = "#f1f5f9"      # slate-100
        BORDER = "#94a3b8"       # slate-400
        SEP = "#e2e8f0"          # slate-200
        TEXT_COLOR = "#0f172a"   # slate-900

        y = 0

        # --- Header row (multi-line markdown) ---
        draw.rectangle([(0, y), (total_w, y + header_h)], fill=HDR_BG)
        cx = LINE_WIDTH
        for ci in range(ncols):
            wrapped_token_lines = hdr_wrapped[ci]
            nlines = len(wrapped_token_lines)
            th = line_h_bold * nlines
            ty = y + int((header_h - th) / 2)
            for li, token_line in enumerate(wrapped_token_lines):
                sx = cx + CELL_PAD_X
                for idx, (word, sty) in enumerate(token_line):
                    f = _seg_font(sty)
                    draw.text((sx, ty + line_h_bold * li), word, font=f, fill=HDR_TEXT)
                    if idx < len(token_line) - 1:
                        sx += draw.textlength(word + ' ', font=f)
                    else:
                        sx += draw.textlength(word, font=f)
            # Vertical divider
            draw.line([(cx, y), (cx, y + header_h)], fill=BORDER, width=LINE_WIDTH)
            cx += px_widths[ci] + LINE_WIDTH
        # Right border
        draw.line([(cx, y), (cx, y + header_h)], fill=BORDER, width=LINE_WIDTH)
        y += header_h

        # Header-bottom separator
        draw.line([(0, y), (total_w, y)], fill=BORDER, width=LINE_WIDTH)

        # --- Data rows (multi-line markdown) ---
        for ri, row in enumerate(data_rows):
            row_h = row_heights[ri]
            bg = ROW_EVEN if ri % 2 == 0 else ROW_ODD
            draw.rectangle([(0, y), (total_w, y + row_h)], fill=bg)
            cx = LINE_WIDTH
            for ci in range(ncols):
                cell_text, cell_color = row[ci] if ci < len(row) else ("", None)
                fill_color = cell_color or TEXT_COLOR
                wrapped_token_lines = wrapped_data[ri][ci]
                n_lines = len(wrapped_token_lines)
                total_text_h = line_h * n_lines
                text_y_offset = y + int((row_h - total_text_h) / 2)
                for li, token_line in enumerate(wrapped_token_lines):
                    sx = cx + CELL_PAD_X
                    for idx, (word, sty) in enumerate(token_line):
                        f = _seg_font(sty)
                        draw.text((sx, text_y_offset + line_h * li), word, font=f, fill=fill_color)
                        if idx < len(token_line) - 1:
                            sx += draw.textlength(word + ' ', font=f)
                        else:
                            sx += draw.textlength(word, font=f)
                # Vertical divider
                draw.line(
                    [(cx, y), (cx, y + row_h)], fill=SEP, width=1,
                )
                cx += px_widths[ci] + LINE_WIDTH
            # Right border
            draw.line([(cx, y), (cx, y + row_h)], fill=BORDER, width=LINE_WIDTH)
            if ri != len(data_rows) - 1:
                draw.line(
                    [(0, y + row_h), (total_w, y + row_h)], fill=SEP, width=1,
                )
            y += row_h

        # Bottom border
        draw.line([(0, y), (total_w, y)], fill=BORDER, width=LINE_WIDTH)

        # ── Save & upload (cache miss — file just rendered) ─────────
        temporary = out_path.with_name(f".{out_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            img.save(temporary, "PNG")
            if temporary.stat().st_size > 20_000_000:
                logger.warning("MAX: Pillow PNG exceeds size limit; retaining text")
                return None
            _png_dimensions(temporary.read_bytes())
            os.replace(temporary, out_path)
        except (OSError, ValueError):
            logger.warning("MAX: Pillow table could not be saved; retaining text", exc_info=True)
            return None
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                logger.debug("MAX: failed to remove temporary Pillow image", exc_info=True)

        token = await self._upload(str(out_path), "image")
        return _with_layout(token, "table")
