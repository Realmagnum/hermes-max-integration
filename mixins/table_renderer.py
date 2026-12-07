from __future__ import annotations

import asyncio
import logging
import math
import os
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache, partial
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from .base import MaxBaseMixin

logger = logging.getLogger(__name__)

# ── Playwright setup (HTML→PNG table renderer) ──────────────────────
# Declared here once; docs and scripts/setup-playwright.py mirror these.
_SETUP_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "setup-playwright.py"
_PLAYWRIGHT_READY_MARKER = ".playwright-ready"
_AUTO_INSTALL_ENV = "MAX_AUTO_INSTALL_PLAYWRIGHT"
_AUTO_SETUP_LOCK = asyncio.Lock()

# All cold Pillow work, including planning, shares one worker per module
# generation. Uploads are independent and do not occupy the render slot.
_PILLOW_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="max-table-pillow")
_PILLOW_MAX_IN_FLIGHT = 5  # distinct cold keys, including the running job


@dataclass
class _PillowJob:
    render: Callable[[], bool]
    started: bool = False
    waiters: set[Future[bool]] = field(default_factory=set)


class _PillowQueue:
    def __init__(self):
        self._lock = Lock()
        self._jobs: dict[Path, _PillowJob] = {}
        self._draining = False

    async def render(self, key: Path, render: Callable[[], bool]) -> bool:
        with self._lock:
            job = self._jobs.get(key)
            if job is None:
                if len(self._jobs) >= _PILLOW_MAX_IN_FLIGHT:
                    return False  # new keys use the existing text fallback under load
                job = self._jobs[key] = _PillowJob(render)
            # Each waiter owns its future: cancellation neither propagates to
            # other callers nor leaves callbacks attached to a shared future.
            waiter: Future[bool] = Future()
            job.waiters.add(waiter)
            if not self._draining:
                try:
                    _PILLOW_WORKER.submit(self._drain)
                except RuntimeError:  # executor shutdown: fall back to text
                    del self._jobs[key]
                    return False
                self._draining = True
        try:
            return await asyncio.wrap_future(waiter)
        finally:
            with self._lock:
                job.waiters.discard(waiter)
                if not job.waiters and not job.started:
                    del self._jobs[key]

    def _drain(self) -> None:
        # Submit one drain, not one executor item per key. Cancelled queued
        # jobs are removed outright, even if Pillow is still busy.
        while True:
            with self._lock:
                if not self._jobs:
                    self._draining = False
                    return
                key = next(iter(self._jobs))
                job = self._jobs[key]
                job.started = True
            error = None
            try:
                result = job.render()
            except BaseException as exc:  # noqa: BLE001 — isolate jobs like executor work items
                result, error = False, exc
            with self._lock:
                del self._jobs[key]
                waiters = tuple(job.waiters)
                job.waiters.clear()
            for waiter in waiters:
                if waiter.set_running_or_notify_cancel():
                    if error is None:
                        waiter.set_result(result)
                    else:
                        waiter.set_exception(error)


_PILLOW_QUEUE = _PillowQueue()


def _env_flag(name: str) -> bool:
    """Coerce an env var to bool: 1/true/yes/on → True."""
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def _playwright_importable() -> bool:
    """True when the `playwright` package can be imported (no side effects)."""
    import importlib.util

    return importlib.util.find_spec("playwright") is not None


def _chromium_browsers_installed() -> bool:
    """True when Playwright's bundled Chromium/headless shell is present.

    Mirrors scripts/setup-playwright.py: checks the platform browser root
    (respects PLAYWRIGHT_BROWSERS_PATH) for chromium-* directories.
    """
    override = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if override:
        root = Path(override)
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        root = Path(base) / "ms-playwright"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Caches" / "ms-playwright"
    else:
        root = Path.home() / ".cache" / "ms-playwright"
    if not root.is_dir():
        return False
    return any(p.name.startswith("chromium") and p.is_dir() for p in root.iterdir())

def _pillow_font_has_cyrillic(font) -> bool:
    """True when the face has a real ``Щ`` glyph (a missing glyph has no mask)."""
    try:
        return font.getmask("Щ").getbbox() is not None
    except (AttributeError, OSError):
        return False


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
        for line in lines:
            if not line.strip():
                continue
            if all(c in '|-: ' for c in line):
                continue
            # Split on | that are actual column separators
            cells_raw = [c.strip() for c in line.strip('|').split('|')]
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

    async def _render_table_html_png(self, rows: list, ncols: int, out_path) -> bool:
        """Render table to PNG via playwright + Chromium. Returns True on success."""
        html = TableRendererMixin._build_table_html(rows, ncols)

        try:
            from playwright.async_api import async_playwright
        except ImportError:
            logger.warning(
                "MAX: playwright not installed — table→PNG via Pillow fallback. "
                "Install with: \"%s\" -m pip install 'playwright>=1.40' && "
                "\"%s\" -m playwright install chromium "
                "(or set %s=true for one-time auto-setup)",
                sys.executable,
                sys.executable,
                _AUTO_INSTALL_ENV,
            )
            return False

        try:
            # Write HTML next to output so a relative path is stable
            html_path = out_path.with_suffix(".html")
            html_path.write_text(html, encoding="utf-8")

            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    channel="chrome" if _chrome_available() else None,
                    args=["--no-sandbox", "--disable-dev-shm-usage"],
                )
                try:
                    page = await browser.new_page(device_scale_factor=2)
                    await page.goto(f"file://{html_path}")
                    await page.wait_for_timeout(120)
                    el = await page.query_selector(".wrap")
                    if el is None:
                        raise RuntimeError("table .wrap element not found")
                    await el.screenshot(path=str(out_path))
                finally:
                    await browser.close()
                # Remove the temp html helper file, keep the PNG
                html_path.unlink(missing_ok=True)
            return out_path.exists()
        except Exception as e:  # noqa: BLE001 — any browser/pw failure → fallback
            hint = ""
            if "Executable doesn't exist" in str(e):
                hint = (
                    f' Chromium missing — run "{sys.executable}" '
                    f"-m playwright install chromium"
                )
            logger.warning("MAX: HTML→PNG render failed (%s)%s; falling back to Pillow", e, hint)
            # cleanup partial html/png
            for pth in (html_path, out_path):
                try:
                    pth.unlink(missing_ok=True)
                except OSError:
                    pass
            return False

    def _table_cache_path(self, table_lines: list, engine: str) -> Path:
        """Content-addressed PNG path for a renderer engine.

        Version each engine independently so layout changes only invalidate
        PNGs from the affected renderer.
        """
        import hashlib

        version = "v7" if engine == "pillow" else "v2"
        digest = hashlib.md5(
            f"{engine}:{version}:{table_lines}".encode(), usedforsecurity=False
        ).hexdigest()[:12]
        return self._table_image_dir / f"table_{digest}.png"

    async def _ensure_playwright_ready(self) -> None:
        """(Opt-in) One-time Playwright setup, guarded by a marker file.

        Triggered by ``MAX_AUTO_INSTALL_PLAYWRIGHT=true``. Runs the bundled
        idempotent ``scripts/setup-playwright.py`` with the gateway venv
        python (``sys.executable``) in a worker thread, then writes a
        ``.playwright-ready`` marker next to the table cache so the
        (potentially 1–2 minute) install runs at most once. A failed setup
        leaves no marker and is retried on the next render.
        """
        marker = self._table_image_dir / _PLAYWRIGHT_READY_MARKER
        async with _AUTO_SETUP_LOCK:
            if marker.exists():
                return  # already attempted — don't stall renders again
            if _playwright_importable() and _chromium_browsers_installed():
                marker.write_text("ok", encoding="utf-8")
                return
            if not _SETUP_SCRIPT.exists():
                logger.warning(
                    "MAX: %s=true but scripts/setup-playwright.py not found — skipping",
                    _AUTO_INSTALL_ENV,
                )
                return
            try:
                proc = await asyncio.to_thread(
                    subprocess.run,
                    [sys.executable, str(_SETUP_SCRIPT), "--quiet"],
                    capture_output=True,
                    text=True,
                    timeout=900,
                )
            except Exception as e:  # noqa: BLE001 — network/pip/timeout failures
                logger.warning("MAX: Playwright auto-install failed to start (%s)", e)
                return
            if proc.returncode == 0:
                marker.write_text("ok", encoding="utf-8")
                logger.info("MAX: Playwright + Chromium auto-installed (one-time setup)")
            else:
                tail = (proc.stderr or proc.stdout or "").strip()[-400:]
                logger.warning(
                    "MAX: Playwright auto-install failed (rc=%s): %s",
                    proc.returncode,
                    tail,
                )

    @staticmethod
    def _pillow_font_tuple(font_size: int, header_size: int):
        """Pick (regular, bold, italic, mono) Pillow fonts that can draw Cyrillic.

        Order: Linux DejaVu → macOS system fonts (Supplemental + Menlo) →
        matplotlib-bundled DejaVu (lazy) → Windows Segoe UI/Consolas. A candidate
        is accepted only if its regular face has a real ``Щ`` glyph, so a font
        without Cyrillic is skipped instead of silently rendering boxes. Returns
        ``(None, None, None, None)`` when nothing qualifies; the caller falls
        back to Pillow's default font at the requested size.
        """
        from PIL import ImageFont

        supp = "/System/Library/Fonts/Supplemental/"
        candidates = [
            ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
            (supp + "Arial.ttf", supp + "Arial Bold.ttf",
             supp + "Arial Italic.ttf", "/System/Library/Fonts/Menlo.ttc"),
            (supp + "Helvetica.ttf", supp + "Helvetica.ttc",
             supp + "HelveticaOblique.ttf", "/System/Library/Fonts/Menlo.ttc"),
            None,  # placeholder for the lazy matplotlib path
            ("C:\\Windows\\Fonts\\segoeui.ttf",
             "C:\\Windows\\Fonts\\segoeuib.ttf",
             "C:\\Windows\\Fonts\\segoeuii.ttf",
             "C:\\Windows\\Fonts\\consola.ttf"),
        ]
        for candidate in candidates:
            try:
                if candidate is None:
                    import matplotlib as _mpl
                    _mpl_dir = os.path.dirname(_mpl.__file__)
                    candidate = (
                        os.path.join(_mpl_dir, "mpl-data", "fonts", "ttf", "DejaVuSans.ttf"),
                        os.path.join(_mpl_dir, "mpl-data", "fonts", "ttf", "DejaVuSans-Bold.ttf"),
                        os.path.join(_mpl_dir, "mpl-data", "fonts", "ttf", "DejaVuSerif.ttf"),
                        os.path.join(_mpl_dir, "mpl-data", "fonts", "ttf", "DejaVuSansMono.ttf"),
                    )
                font = ImageFont.truetype(candidate[0], font_size)
                if not _pillow_font_has_cyrillic(font):
                    continue  # no Cyrillic glyph in this face
                return (
                    font,
                    ImageFont.truetype(candidate[1], header_size),
                    ImageFont.truetype(candidate[2], font_size),
                    ImageFont.truetype(candidate[3], max(10, font_size - 4)),
                )
            except (OSError, ImportError):
                continue
        return (None, None, None, None)

    async def _render_table_as_image(self, table_lines: list) -> str | None:
        """Render pipe-delimited table lines as a clean PNG and upload to MAX.

        Returns upload token on success, None on failure.

        Rendering strategy (preferred → fallback):
          1) HTML→PNG via Playwright + Chromium (variant A: fixed layout,
             native emoji, never overflows cells)
          2) Pillow ImageDraw (legacy) if playwright/browser is unavailable

        Cache is content-addressed by table text AND renderer engine, so a
        switch from Pillow to Playwright never serves stale images.
        """
        # ── (opt-in) one-time Playwright auto-setup ───────────────────
        if _env_flag(_AUTO_INSTALL_ENV):
            await self._ensure_playwright_ready()

        # ── Cache hit? (engine-aware; rendering is deterministic, so
        #    identical tables reuse the same PNG per engine) ───────────
        engine = "html" if _playwright_importable() else "pillow"
        out_path = self._table_cache_path(table_lines, engine)
        if out_path.exists():
            token = await self._upload(str(out_path), "image")
            return token

        parsed = None
        if engine == "html":
            parsed = TableRendererMixin._parse_table_rows(table_lines)
            rows, ncols = parsed
            if not rows or ncols == 0:
                return None
            if await self._render_table_html_png(rows, ncols, out_path):
                try:
                    token = await self._upload(str(out_path), "image")
                    if token:
                        return token
                    logger.warning("MAX: HTML→PNG rendered but upload failed; falling back")
                except Exception as e:  # noqa: BLE001
                    logger.warning("MAX: HTML→PNG upload error (%s); falling back to Pillow", e)
            out_path = self._table_cache_path(table_lines, "pillow")

        if not out_path.exists():
            # Even a narrow final PNG can require every width trial. Do not
            # plan it on the loop merely to decide whether to use the worker.
            key = out_path.absolute()
            if not await _PILLOW_QUEUE.render(key, partial(self._render_pillow_cached, table_lines, key, parsed)):
                return None
        return await self._upload(str(out_path), "image")

    def _render_pillow_cached(self, table_lines: list, out_path: Path, parsed: tuple | None) -> bool:
        try:
            if out_path.exists():  # another request may have just published it
                return True
            rows, ncols = parsed if parsed is not None else self._parse_table_rows(table_lines)
            return bool(rows and ncols and self._render_pillow_png(rows, ncols, out_path))
        except Exception as exc:  # noqa: BLE001 — render/cache failure keeps the text fallback
            logger.warning("MAX: Pillow PNG render failed (%s); falling back to text", exc)
            return False

    def _render_pillow_png(self, rows: list, ncols: int, out_path: Path) -> bool:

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
        except ImportError:
            logger.warning("MAX: Pillow not installed, cannot render table as image")
            return False

        # MAX fits the PNG to the available chat width. At 360px this budget
        # keeps 40px monospace at >=12px (the approved sample used 45px on
        # 1440px, i.e. 11.25px). The delivered PNG is never resampled.
        MAX_WIDTH = 1200
        MAX_HEIGHT = 7680  # MAX image upload dimension limit
        CELL_PAD_X = 18
        CELL_PAD_Y = 20
        LINE_WIDTH = 2
        FONT_SIZE = 44
        HEADER_FONT_SIZE = 46

        font, font_bold, font_italic, font_code = self._pillow_font_tuple(
            FONT_SIZE, HEADER_FONT_SIZE,
        )
        if font is None:
            font = ImageFont.load_default(size=FONT_SIZE)
            font_bold = ImageFont.load_default(size=HEADER_FONT_SIZE)
            font_italic = font
            font_code = ImageFont.load_default(size=FONT_SIZE - 4)

        measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        import re as _md_re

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

        fonts = {"plain": font, "bold": font_bold, "italic": font_italic, "code": font_code}

        def _tokens(text: str, header: bool) -> list:
            return [
                (word, fonts["bold" if header and style == "plain" else style])
                for segment, style in _parse_md_segments(text)
                for word in segment.split()
            ]

        @lru_cache(maxsize=4096)
        def _advance(text, face):
            return measure.textlength(text, font=face)

        _char_w: dict = {}

        def _char_advance(char, face):
            key = (id(face), char)
            w = _char_w.get(key)
            if w is None:
                w = _advance(char, face)
                _char_w[key] = w
            return w

        def _wrap(tokens, width):
            # Keep a little room before the horizontal padding for italic
            # overhang and bearings. Use the actual draw advances for spaces.
            avail = width - 2 * CELL_PAD_X - 4
            lines, current = [], []
            used = 0.0
            for word, face in tokens:
                ww = _advance(word, face)
                if current and used + ww > avail:
                    lines.append(current)
                    current, used = [], 0.0
                if ww > avail:
                    # A wrapped piece is one draw token, so it gets no extra
                    # letter-spacing and no synthetic spaces inside a path.
                    # Advances are context-independent only for the monospace code
                    # face without shaping (RAQM gives "a" + U+0301 one advance);
                    # kerned proportional words are measured at every step, as
                    # before: kerning can cancel across a word while moving where
                    # a prefix fits.
                    additive = face is font_code and abs(
                        sum(_char_advance(c, face) for c in word) - ww
                    ) <= 0.5
                    part, est = "", 0.0
                    for char in word:
                        if additive:
                            est += _char_advance(char, face)
                            fits = est <= avail
                        else:
                            fits = not part or _advance(part + char, face) <= avail
                        if part and not fits:
                            # Prefer a path separator when it is reasonably
                            # close to the fit boundary; otherwise split the
                            # long component without discarding any character.
                            pivot = part.rfind("/") + 1 if face is font_code else 0
                            cut = pivot if 2 * pivot >= len(part) else len(part)
                            lines.append([(part[:cut], face)])
                            if additive:
                                est -= sum(_char_advance(c, face) for c in part[:cut])
                            part = part[cut:]
                        part += char
                    word = part
                current.append((word, face))
                used += _advance(word + " ", face)
            return lines + [current] if current else lines or [[]]

        # Wide columns need roughly four ems before wrapping becomes excessive;
        # naturally short columns only need their measured width. Pack columns
        # in order, stacking panels only when their minimum widths don't fit.
        pad = 2 * CELL_PAD_X + 4
        floor = 4 * HEADER_FONT_SIZE + pad
        token_rows = [
            [_tokens(text, ri == 0) for text, _ in row]
            for ri, row in enumerate(cells_info)
        ]
        preferred_widths = []
        for ci in range(ncols):
            widest = max(
                sum(_advance(word + (" " if i < len(row[ci]) - 1 else ""), face)
                    for i, (word, face) in enumerate(row[ci]))
                for row in token_rows
            )
            preferred_widths.append(math.ceil(widest) + pad)
        # A split header word reads as a typo ("Инструмен" + "т"), so a squeezed
        # column keeps at least its longest header word, within reason.
        header_cap = 8 * HEADER_FONT_SIZE + pad
        header_min = [
            min(
                max(
                    (
                        math.ceil(_advance(word, face))
                        for word, face in token_rows[0][ci]
                    ),
                    default=0,
                )
                + pad,
                header_cap,
            )
            for ci in range(ncols)
        ]
        groups = []
        start, min_width = 0, LINE_WIDTH
        for ci, width in enumerate(preferred_widths):
            col_min = min(width, floor) + LINE_WIDTH
            if min_width + col_min > MAX_WIDTH:
                groups.append((start, ci))
                start, min_width = ci, LINE_WIDTH
            min_width += col_min
        groups.append((start, ncols))

        line_h = max(
            face.getbbox("Ag")[3] - face.getbbox("Ag")[1] for face in fonts.values()
        ) + 4
        panel_gap = CELL_PAD_Y

        # Wrapping is the hot path (one textlength per character of a long code
        # span); every trial of a plan re-asks the same cells at the same widths.
        _wrap_cache: dict[tuple[int, int, int], list] = {}

        def _lines(ci: int, ri: int, width: int) -> list:
            key = (ci, ri, width)
            cached = _wrap_cache.get(key)
            if cached is None:
                cached = _wrap(token_rows[ri][ci], width)
                _wrap_cache[key] = cached
            return cached

        def _plan(panel_groups, *, max_width=MAX_WIDTH, squeeze=True, line_limit=None):
            panels = []
            for start, stop in panel_groups:
                budget = max_width - LINE_WIDTH * (stop - start + 1)
                if budget <= 0:
                    return None
                preferred = [min(width, budget) for width in preferred_widths[start:stop]]
                widths = preferred
                if sum(preferred) > budget:
                    # Do not shrink naturally short columns. Divide the available
                    # space among the others in proportion to their unmet demand.
                    floors = [min(width, floor) for width in preferred]
                    if sum(floors) > budget:
                        return None
                    if squeeze:
                        # Never below a column's header word, while that fits.
                        raised = [
                            min(max(lo, header_min[start + ci]), hi)
                            for ci, (lo, hi) in enumerate(zip(floors, preferred))
                        ]
                        if sum(raised) < budget:
                            floors = raised
                    slack = budget - sum(floors)
                    demand = sum(preferred) - sum(floors)
                    widths = [lo + (hi - lo) * slack // demand for lo, hi in zip(floors, preferred)]

                    def _panel_lines(ws, first) -> int:
                        return sum(
                            max(len(_lines(first + ci, ri, w)) for ci, w in enumerate(ws))
                            for ri in range(len(token_rows))
                        )

                    # A share that does not lower the panel is handed on: try each
                    # column at its floor and keep that whenever the panel does not
                    # grow. The header floor still keeps the column's word whole.
                    if squeeze:
                        score = _panel_lines(widths, start)
                        for ci in range(len(widths)):
                            if widths[ci] <= floors[ci]:
                                continue
                            freed = widths[ci] - floors[ci]
                            others = [
                                j for j in range(len(widths)) if j != ci and widths[j] > floors[j]
                            ]
                            cand = list(widths)
                            cand[ci] = floors[ci]
                            if others:
                                o_demand = sum(preferred[j] - floors[j] for j in others)
                                for j in others:
                                    cand[j] = min(
                                        preferred[j],
                                        widths[j] + freed * (preferred[j] - floors[j]) // o_demand,
                                    )
                            cand_score = _panel_lines(cand, start)
                            if cand_score <= score:
                                widths, score = cand, cand_score
                if max_width > MAX_WIDTH:
                    # Reclaim can leave a few pixels unused after integer
                    # division. Fill them without exceeding preferred widths.
                    remaining = budget - sum(widths)
                    for ci, hi in enumerate(preferred):
                        extra = min(remaining, hi - widths[ci])
                        widths[ci] += extra
                        remaining -= extra
                        if not remaining:
                            break
                wrapped = [
                    [_lines(start + ci, ri, width) for ci, width in enumerate(widths)]
                    for ri in range(len(token_rows))
                ]
                row_lines = [max(map(len, row)) for row in wrapped]
                if line_limit is not None and sum(row_lines) > line_limit:
                    return None
                heights = [2 * CELL_PAD_Y + line_h * count for count in row_lines]
                panel_width = sum(widths) + LINE_WIDTH * (len(widths) + 1)
                if panel_width > max_width:
                    return None
                panels.append((start, panel_width, widths, wrapped, heights))

            canvas_height = (
                sum(sum(panel[4]) + LINE_WIDTH for panel in panels) + panel_gap * (len(panels) - 1)
            )
            if canvas_height <= MAX_HEIGHT:
                return panels, canvas_height
            return None

        # Prefer the chat-preview width, but widen a single panel before
        # accepting excessive wrapping or falling back to the 1200px layouts.
        for max_width in (MAX_WIDTH, 2400, 3600):
            plan = _plan([(0, ncols)], max_width=max_width, line_limit=4 * len(token_rows))
            if plan is not None:
                break
        else:
            plan = _plan(groups) or _plan(groups, squeeze=False)
        if plan is None:
            # Fixed groups can keep long columns together, sharing wrapped row
            # height instead of paying for those rows in separate panels.
            per_panel = (MAX_WIDTH - LINE_WIDTH) // (floor + LINE_WIDTH)
            fixed_groups = [(i, min(i + per_panel, ncols)) for i in range(0, ncols, per_panel)]
            if fixed_groups != groups:
                plan = _plan(fixed_groups) or _plan(fixed_groups, squeeze=False)
            if plan is None:
                return False  # send() uses the existing text table fallback

        panels, canvas_height = plan
        canvas_width = max(panel[1] for panel in panels)

        def _draw_png(output, **options):
            img = Image.new("RGB", (canvas_width, canvas_height), "#ffffff")
            draw = ImageDraw.Draw(img)
            BORDER = "#94a3b8"
            SEP = "#e2e8f0"
            y = 0
            for start, panel_width, widths, wrapped, heights in panels:
                for ri, (row, height) in enumerate(zip(wrapped, heights)):
                    header = ri == 0
                    bg = "#1e293b" if header else ("#ffffff" if ri % 2 else "#f1f5f9")
                    draw.rectangle([(0, y), (panel_width - 1, y + height)], fill=bg)
                    cx = LINE_WIDTH
                    for ci, (lines, width) in enumerate(zip(row, widths)):
                        cell_color = cells_info[ri][start + ci][1]
                        fill = "#ffffff" if header else cell_color or "#0f172a"
                        ty = y + (height - len(lines) * line_h) // 2
                        for li, tokens in enumerate(lines):
                            x = cx + CELL_PAD_X
                            for word, face in tokens:
                                draw.text((x, ty + li * line_h), word, font=face, fill=fill)
                                x += _advance(word + " ", face)
                        draw.line([(cx, y), (cx, y + height)], fill=BORDER if header else SEP,
                                  width=LINE_WIDTH if header else 1)
                        cx += width + LINE_WIDTH
                    draw.line([(cx - 1, y), (cx - 1, y + height)], fill=BORDER, width=LINE_WIDTH)
                    # Draw this row's top separator after its background so it
                    # doesn't paint over the header/body or body/body separator.
                    if not header:
                        draw.line([(0, y), (panel_width - 1, y)], fill=BORDER if ri == 1 else SEP)
                    y += height
                draw.line([(0, y), (panel_width - 1, y)], fill=BORDER, width=LINE_WIDTH)
                y += LINE_WIDTH + panel_gap
            img.save(output, "PNG", **options)

        # Write beside the destination, close, then atomically publish. Do
        # not buffer a second copy of the encoded PNG in memory.
        temp_path = None
        try:
            with NamedTemporaryFile(dir=out_path.parent, suffix=".tmp", delete=False) as png:
                temp_path = Path(png.name)
                options = {"compress_level": 1} if canvas_width > MAX_WIDTH else {}
                _draw_png(png, **options)  # keep ordinary PNGs byte-identical
            temp_path.replace(out_path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        return True


def _chrome_available() -> bool:
    """Return True if a system Chrome/Chromium binary can be found.

    Used to pick Playwright's `channel="chrome"` (uses installed Chrome)
    vs the bundled Chromium. When playwright is not installed at all this
    function is not even reached (import above fails first).
    """
    import shutil

    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if shutil.which(name):
            return True
    # macOS app bundle
    candidates = (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    )
    return any(os.path.isfile(p) for p in candidates)

