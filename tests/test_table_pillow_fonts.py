"""Pillow fallback renderer: Cyrillic-capable fonts and a phone-legible scale.

Regression for the 2026-12-01 Mac incident: with MAX_TABLE_AS_IMAGE=true and no
Playwright in the gateway environment, every table went through the Pillow
fallback, whose font list only knew Linux (DejaVu), matplotlib and Windows
(Segoe). On macOS all candidates miss, ``ImageFont.load_default()`` is used, and
Cyrillic renders as blank boxes at an 18 px cell font — unreadable in MAX.
"""

import asyncio
import hashlib
import json
import re
import threading
from io import BytesIO
from pathlib import Path
from time import perf_counter

import httpx
import pytest
from max.mixins import table_renderer as tr
from max.mixins import upload_stream
from PIL import Image, ImageDraw

import adapter

TABLE_LINES = [
    "| Инструмент | Окружение |",
    "|---|---|",
    "| Telegram MCP | `~/.hermes/local-runtime/telegram-mcp-v3.3.50/.venv` |",
    "| Scrapling | `~/.hermes/local-runtime/scrapling/venv` |",
]


def _renderer():
    inst = adapter.MaxAdapter.__new__(adapter.MaxAdapter)
    inst._upload = None  # the render helper is awaited separately from upload
    return inst


async def _no_cdp(*_args, **_kwargs) -> bool:
    return False


def _pillow_cache_key(lines: list[str]) -> str:
    rows, ncols = tr.TableRendererMixin._parse_table_rows(lines)
    return f"pillow:auto:{tr.select_layout(rows, ncols, 'auto')}"


def _pillow_render(monkeypatch, tmp_path: Path, lines=TABLE_LINES) -> Path:
    """Use real Pillow layout and cache, with no network or auto-install."""
    async def fake_upload(file_path, media_type):
        assert media_type == "image"
        return file_path

    monkeypatch.setattr(tr, "render_html_to_png", _no_cdp)
    inst = _renderer()
    inst._upload = fake_upload
    inst._table_image_dir = tmp_path
    token = adapter.asyncio.run(inst._render_table_as_image(lines))
    assert token is not None
    out = Path(token)
    assert out.is_file()
    return out


@pytest.fixture
def offline_pillow_send(monkeypatch, tmp_path, max_config):
    monkeypatch.setattr(tr, "render_html_to_png", _no_cdp)
    inst = adapter.MaxAdapter(max_config)
    inst._table_as_image = True
    inst._table_layout = "table"
    inst._table_image_dir = tmp_path
    requests, uploads = [], []

    def handle(request):
        assert request.method == "POST"
        requests.append((request.url.path, json.loads(request.content or b"{}")))
        if request.url.path == "/uploads":
            assert request.url.params["type"] == "image"
            return httpx.Response(200, json={"url": "https://cdn.max.ru/upload"})
        assert request.url.path == "/messages"
        return httpx.Response(200, json={"message": {"message_id": "offline"}})

    class CdnSession:
        status = 200

        def __init__(self, *, connector, **kwargs):
            self.connector = connector

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            await self.connector.close()

        def post(self, url, *, data, **kwargs):
            assert url == "https://cdn.max.ru/upload"
            self.body = data() if callable(data) else data
            self._response_sent = False
            self._consumed = False
            return self

        async def _consume(self):
            if self._consumed:
                return
            self._consumed = True
            sink = BytesIO()
            if hasattr(self.body, "write"):
                class Writer:
                    async def write(self, chunk):
                        sink.write(chunk)

                await self.body.write(Writer())
            else:
                async for chunk in self.body:
                    sink.write(chunk)
            raw = sink.getvalue()
            png = raw.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--", 1)[0]
            with Image.open(BytesIO(png)) as im:
                assert im.format == "PNG"
                im.load()
                uploads.append(im.size)

        @property
        def content(self):
            session = self

            class _Content:
                async def read(self, _n=-1):
                    await session._consume()
                    if session._response_sent:
                        return b""
                    session._response_sent = True
                    return b'{"token": "pillow-token"}'

            return _Content()

        async def json(self):
            await self._consume()
            return {"token": "pillow-token"}

    monkeypatch.setattr("aiohttp.ClientSession", CdnSession)

    async def send(lines):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            inst._http_client = client
            result = await inst.send("user:123", "\n".join(lines))
        assert result.success, result
        return requests, uploads

    return send


# Fictional observatories, with mixed short/long cells and Cyrillic wrapping.
OBSERVATORY_ROWS = [
    ("Башня Кометы", "Готово к наблюдению", "Над площадкой установили новый защитный купол; обзор открывается после окончания вечерней настройки."),
    ("Медный Маяк", "Ожидается проверка", "На крышке телескопа осталась влага, поэтому команда отложила калибровку до утра."),
    ("Окно Севера", "Открыто с оговорками", "Для доступа на верхнюю площадку нужно дождаться сигнала дежурного и закрыть внутреннюю дверь."),
    ("Три Линзы, Ясень", "Осмотр не завершён", "Образцы с пробной площадки хранятся отдельно; журнал замеров заполнен только наполовину."),
    ("Синий Холм, Ключ", "Требуется настройка", "В запасном павильоне проверили приводы, но ещё не настроили механизм поворота."),
    ("Фонарь, Тихий Берег", "Пока закрыто", "В журнале отмечено небольшое смещение зеркала после замены крепления."),
    ("Грани, Парус, Ручей", "Сборка продолжается", "Три небольших прибора устанавливают на одной раме; для каждого предусмотрен отдельный кожух."),
    ("Лунный Сад", "Ожидается проверка", "Перед открытием площадки нужно заменить табличку и проверить освещение дорожки."),
    ("Клён, Серебро", "Сборка продолжается", "Привезли дополнительные опоры для двух штативов и пустой ящик для линз."),
    ("Порог, Ландыш, Луч", "Не запланировано", "Зимний график не предусматривает ночных наблюдений: площадка находится в ремонте."),
    ("Чайка, Облако", "Пока закрыто", "После тренировки временную мачту сняли, а сигнальный фонарь перенесли в мастерскую."),
]


def _observatory_comparison(ncols, row_count):
    headers = ["Площадка", "Тип", "Статус", "Сведения", "Условия", "Оговорки", "Проверка", "Заметка"][:ncols]
    cells = []
    for i in range(row_count):
        name, status, note = OBSERVATORY_ROWS[i % len(OBSERVATORY_ROWS)]
        more = [OBSERVATORY_ROWS[(i + j) % len(OBSERVATORY_ROWS)][2] for j in range(1, ncols - 4)]
        short_note = " ".join(OBSERVATORY_ROWS[(i + 1) % len(OBSERVATORY_ROWS)][2].split()[:5])
        cells.append([name, "Купол", status, note, *more, short_note])
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "---|" * ncols,
        *("| " + " | ".join(row) + " |" for row in cells),
    ]
    return lines, [headers, *cells]


@pytest.mark.asyncio
@pytest.mark.parametrize(("ncols", "cap"), [(5, 2400), (8, 3600)])
async def test_pillow_wide_table_stays_in_one_panel(monkeypatch, offline_pillow_send, ncols, cap):
    if ncols == 5:
        lines, source = _observatory_comparison(ncols, len(OBSERVATORY_ROWS))
    else:
        # With eight equal long columns, 2400px fits one word per line
        # but 3600px fits two, bringing the average down to four or fewer.
        headers = list("АБВГДЕЖЗ")
        cells = [["Россия " * 6 + "Россия"] * ncols for _ in OBSERVATORY_ROWS]
        source = [headers, *cells]
        lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * ncols,
                 *("| " + " | ".join(row) + " |" for row in cells)]
    draws = []
    text = ImageDraw.ImageDraw.text

    def trace(draw, xy, value, *args, **kwargs):
        draws.append((xy, value, kwargs["fill"], kwargs["font"].size))
        return text(draw, xy, value, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", trace)
    requests, uploads = await offline_pillow_send(lines)
    assert [path for path, _ in requests] == ["/uploads", "/messages"]
    ((width, height),) = uploads
    assert cap - 1200 < width <= cap and height <= 7680, uploads
    if cap == 3600:
        assert width == cap
    header = [(xy, value) for xy, value, fill, size in draws if fill == "#ffffff" and size == 46]
    assert len({y for (_, y), _ in header}) == 1
    assert [value for _, value in header] == source[0]

    # Draw visits each cell in row-major order. Rejoin words and broken pieces,
    # ignoring only the spaces Pillow represents by positions instead of ink.
    body = iter(draws[len(header):])
    for row in source[1:]:
        for cell in row:
            expected = "".join(cell.split())
            drawn = ""
            while len(drawn) < len(expected):
                _, piece, fill, size = next(body)
                assert fill == "#0f172a" and size == 44
                drawn += piece
            assert drawn == expected
    assert next(body, None) is None


@pytest.mark.asyncio
async def test_pillow_wide_observatory_table_render_time(offline_pillow_send):
    lines, _ = _observatory_comparison(6, 20)
    start = perf_counter()
    _, uploads = await offline_pillow_send(lines)
    elapsed = perf_counter() - start
    print(f"6×20 observatory table: {elapsed:.3f} s (including offline send and PNG decode)")
    ((width, height),) = uploads
    assert 1200 < width <= 3600 and height <= 7680, uploads
    assert elapsed <= 4.0


@pytest.mark.asyncio
async def test_pillow_tall_table_sends_text_without_canvas_or_upload(
    monkeypatch, tmp_path, offline_pillow_send,
):
    # 2400 characters overflow every allocation; 1500 now fits as a 1194×7028 PNG
    # once the slack of the four short columns is handed to the long one.
    cells = ["x" * 2400, *["x" * 50] * 4]
    lines = ["| Name | Owner | Age | Tier | Plan |", "|---|---|---|---|---|",
             "| " + " | ".join(f"`{cell}`" for cell in cells) + " |"]
    allocations = []
    new = Image.new

    def trace(mode, size, *args, **kwargs):
        allocations.append(size)
        return new(mode, size, *args, **kwargs)

    monkeypatch.setattr(Image, "new", trace)
    requests, uploads = await offline_pillow_send(lines)
    assert allocations == [(1, 1)]  # text measurement is not a table canvas
    assert not uploads
    assert [path for path, _ in requests] == ["/messages"]
    body = requests[0][1]
    assert "attachments" not in body
    assert lines[0] in body["text"] and cells[0] in body["text"]
    data_row = body["text"].splitlines()[-1].replace("\u200b", "")
    assert [cell.strip(" `") for cell in data_row.split("|")[1:-1]] == cells
    assert not list(tmp_path.glob("*.png"))


@pytest.mark.asyncio
@pytest.mark.parametrize(("height", "short_rows", "wrapped_lines"), [(7680, 69, 48), (7681, 68, 50)])
async def test_pillow_canvas_height_boundary(
    monkeypatch, offline_pillow_send, height, short_rows, wrapped_lines,
):
    # Fix only row-height measurement so the exact boundary is portable across
    # installed fonts. Keep actual advances, wrapping, drawing and PNG encoding.
    from PIL import ImageFont

    bbox = ImageFont.FreeTypeFont.getbbox

    def fixed_ag(font, text, *args, **kwargs):
        if text == "Ag":
            return (0, 0, 50, 37)  # line_h = 41 with leading
        return bbox(font, text, *args, **kwargs)

    monkeypatch.setattr(ImageFont.FreeTypeFont, "getbbox", fixed_ag)
    # Each code word fits the full column, but two words cannot fit together.
    word = "`" + "X" * 36 + "`"
    lines = ["| A |", "|---|", *["| X |"] * short_rows,
             "| " + " ".join([word] * wrapped_lines) + " |"]
    requests, uploads = await offline_pillow_send(lines)
    ((width, actual_height),) = uploads
    assert [path for path, _ in requests] == ["/uploads", "/messages"]
    if height == 7680:
        assert (width, actual_height) == (1200, height)
    else:
        # The 1200px canvas would be 7681px tall; only the wider retry fits.
        assert 1200 < width <= 2400 and actual_height <= 7680


@pytest.mark.asyncio
async def test_pillow_short_columns_share_one_panel_in_send(monkeypatch, offline_pillow_send):
    headers = ["Name", "Owner", "Age", "Tier", "Plan", "Score"]
    cells = [[f"Item{i:02}", "Ops", "28", "A", "Pro", str(i)] for i in range(50)]
    lines = ["| " + " | ".join(headers) + " |", "|---|---|---|---|---|---|",
             *("| " + " | ".join(row) + " |" for row in cells)]
    drawn_headers, drawn_cells = [], []
    text = ImageDraw.ImageDraw.text

    def trace(draw, xy, value, *args, **kwargs):
        if kwargs["fill"] == "#ffffff":
            drawn_headers.append((xy[1], value))
        else:
            drawn_cells.append(value)
        return text(draw, xy, value, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", trace)
    requests, uploads = await offline_pillow_send(lines)
    assert [path for path, _ in requests] == ["/uploads", "/messages"]
    assert len(uploads) == 1
    width, height = uploads[0]
    assert width <= 1200 and height <= 7680, uploads
    assert requests[-1][1]["attachments"] == [
        {"type": "image", "payload": {"token": "pillow-token"}},
    ]
    assert [value for _, value in drawn_headers] == headers
    assert len({y for y, _ in drawn_headers}) == 1  # all six share one header band
    assert drawn_cells == [value for row in cells for value in row]


@pytest.mark.asyncio
async def test_pillow_retries_fixed_groups_within_height_limit(monkeypatch, offline_pillow_send):
    """When the compact plan is too tall but fixed column groups fit, the PNG
    is kept instead of falling back to text. The row count that leaves this
    window depends on the font metrics (8 on macOS Menlo, fewer on DejaVu), so
    the test looks for it; past the window both plans must send text."""
    code = "X" * 150
    row = "| " + " | ".join([f"`{code}`"] * 4 + ["1", "Archived"]) + " |"
    allocations, header_bands = [], {}
    new, text = Image.new, ImageDraw.ImageDraw.text

    def trace_new(mode, size, *args, **kwargs):
        allocations.append(size)
        return new(mode, size, *args, **kwargs)

    def trace_text(draw, xy, value, *args, **kwargs):
        if kwargs["fill"] == "#ffffff":
            header_bands.setdefault(xy[1], []).append(value)
        return text(draw, xy, value, *args, **kwargs)

    monkeypatch.setattr(Image, "new", trace_new)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", trace_text)
    requests, uploads = [], []
    for row_count in range(3, 13):
        allocations.clear()
        header_bands.clear()
        requests.clear()
        uploads.clear()
        requests, uploads = await offline_pillow_send(
            ["| A | B | C | D | I | F |", "|---|---|---|---|---|---|", *[row] * row_count]
        )
        if len(uploads) == 1 and len(header_bands) == 1:
            continue  # the compact plan still fits
        if len(uploads) == 1:
            (size,) = uploads
            assert size[0] <= 1200 and size[1] <= 7680
            assert [path for path, _ in requests] == ["/uploads", "/messages"]
            assert allocations == [(1, 1), size]
            assert list(header_bands.values()) == [["A", "B", "C", "D", "I"], ["F"]]
            assert requests[-1][1]["attachments"] == [
                {"type": "image", "payload": {"token": "pillow-token"}},
            ]
            return
        break  # text: both plans overflow, and stay so for taller tables
    pytest.skip("no row count leaves a fixed-group retry window for these font metrics")


@pytest.mark.asyncio
async def test_pillow_keeps_squeezed_grouped_fallback(monkeypatch, offline_pillow_send):
    # The extra-wide single panels still miss the quality gate. Only the
    # squeezed 1200px fallback gives enough space to the first code span.
    cells = ["X" * 4500, "Y" * 60]
    lines = ["| A | B |", "|---|---|", "| `" + "` | `".join(cells) + "` |"]
    draws = []
    text = ImageDraw.ImageDraw.text

    def trace(draw, xy, value, *args, **kwargs):
        if kwargs["fill"] == "#0f172a":
            draws.append(value)
        return text(draw, xy, value, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", trace)
    requests, uploads = await offline_pillow_send(lines)
    assert [path for path, _ in requests] == ["/uploads", "/messages"]
    ((width, height),) = uploads
    assert width == 1200 and height <= 7680
    assert "".join(draws) == "".join(cells)


@pytest.mark.asyncio
async def test_pillow_keeps_plain_compact_fallback(offline_pillow_send):
    # Even at 3600px this cell needs too many lines for the quality gate,
    # but the old 1200px plain plan still fits in height.
    lines = ["| Name |", "|---|", "| `" + "X" * 1500 + "` |"]
    requests, uploads = await offline_pillow_send(lines)
    ((width, height),) = uploads
    assert width == 1200 and height <= 7680
    assert [path for path, _ in requests] == ["/uploads", "/messages"]


@pytest.mark.asyncio
async def test_pillow_retries_plain_fixed_groups(monkeypatch, offline_pillow_send):
    # Control planner measurements only: the raised header floor makes the
    # other code cells too narrow to fit in height. Plain fixed groups fit.
    from PIL import ImageFont

    bbox = ImageFont.FreeTypeFont.getbbox

    def fixed_ag(font, value, *args, **kwargs):
        return (0, 0, 48, 46) if value == "Ag" else bbox(font, value, *args, **kwargs)

    monkeypatch.setattr(ImageFont.FreeTypeFont, "getbbox", fixed_ag)
    monkeypatch.setattr(ImageDraw.ImageDraw, "textlength", lambda _, value, **kw: 24 * len(value))
    header = "Configurationparameters"
    row = "| " + " | ".join(["`" + "X" * 200 + "`"] * 4 + ["1", "Filed"]) + " |"
    lines = [f"| {header} | B | C | D | I | F |", "|---|---|---|---|---|---|", *[row] * 6]
    headers, bands = [], []
    text, rectangle = ImageDraw.ImageDraw.text, ImageDraw.ImageDraw.rectangle

    def trace_text(draw, xy, value, *args, **kwargs):
        if kwargs["fill"] == "#ffffff":
            headers.append(value)
        return text(draw, xy, value, *args, **kwargs)

    def trace_band(draw, xy, *args, **kwargs):
        if kwargs["fill"] == "#1e293b":
            bands.append(xy)
        return rectangle(draw, xy, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", trace_text)
    monkeypatch.setattr(ImageDraw.ImageDraw, "rectangle", trace_band)
    _, uploads = await offline_pillow_send(lines)
    ((width, height),) = uploads
    assert width <= 1200 and height <= 7680
    assert len(bands) == 2
    assert headers[-5:] == ["B", "C", "D", "I", "F"]
    assert len(headers[:-5]) > 1 and "".join(headers[:-5]) == header


@pytest.mark.asyncio
async def test_pillow_taller_table_sends_text_after_both_plans(
    monkeypatch, tmp_path, offline_pillow_send,
):
    code = "X" * 150
    row = "| " + " | ".join([f"`{code}`"] * 4 + ["1", "Archived"]) + " |"
    lines = ["| A | B | C | D | I | F |", "|---|---|---|---|---|---|", *[row] * 10]
    allocations = []
    new = Image.new

    def trace_new(mode, size, *args, **kwargs):
        allocations.append(size)
        return new(mode, size, *args, **kwargs)

    monkeypatch.setattr(Image, "new", trace_new)
    requests, uploads = await offline_pillow_send(lines)
    assert allocations == [(1, 1)]
    assert not uploads and not list(tmp_path.glob("*.png"))
    assert requests and all(path == "/messages" for path, _ in requests)
    assert all("attachments" not in body for _, body in requests)


@pytest.mark.parametrize("version", ["v2", "v5", "v6"])
def test_pillow_ignores_stale_png_in_cache(monkeypatch, tmp_path, version):
    digest = hashlib.md5(f"pillow:{version}:{TABLE_LINES}".encode(), usedforsecurity=False)
    stale = tmp_path / f"table_{digest.hexdigest()[:12]}.png"
    Image.new("RGB", (1, 1)).save(stale)
    original = stale.read_bytes()

    fresh = _pillow_render(monkeypatch, tmp_path)
    assert fresh != stale
    with Image.open(fresh) as im:
        assert im.format == "PNG" and im.width > 1
        im.load()
    assert stale.read_bytes() == original
    assert _pillow_render(monkeypatch, tmp_path) == fresh


def _cold_pillow(monkeypatch, tmp_path):
    monkeypatch.setattr(tr, "render_html_to_png", _no_cdp)
    inst = _renderer()
    inst._table_image_dir = tmp_path
    uploaded = []

    async def upload(file_path: str, media_type: str) -> str:
        published = Path(file_path)
        data = published.read_bytes()
        assert media_type == "image" and 0 < len(data) <= upload_stream.UPLOAD_LIMITS["image"]
        with Image.open(published) as png:
            assert png.format == "PNG" and 1200 < png.width <= 3600 and png.height <= 7680
            png.load()
        uploaded.append((published, hashlib.sha256(data).hexdigest()))
        return file_path

    inst._upload = upload
    return inst, uploaded


@pytest.mark.asyncio
async def test_pillow_cold_work_coalesces_and_serializes_after_cancellation(monkeypatch, tmp_path):
    inst, uploads = _cold_pillow(monkeypatch, tmp_path)
    # Join across adapter instances sharing the cache, not just one chat.
    peer = _renderer()
    peer._table_image_dir, peer._upload = tmp_path, inst._upload
    first, _ = _observatory_comparison(5, 11)
    second = [first[0].replace("Площадка", "Станция"), *first[1:]]
    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    measuring, release = asyncio.Event(), threading.Event()
    plans, encodes = [], []
    new, save = Image.new, Image.Image.save

    def trace_new(mode, size, *args, **kwargs):
        if size == (1, 1):  # first allocation of the real planner
            plans.append(threading.get_ident())
            if len(plans) == 1:
                loop.call_soon_threadsafe(measuring.set)
                if plans[0] != loop_thread:
                    assert release.wait(5), "planner was not released"
        return new(mode, size, *args, **kwargs)

    def trace_save(image, *args, **kwargs):
        encodes.append(threading.get_ident())
        return save(image, *args, **kwargs)

    monkeypatch.setattr(Image, "new", trace_new)
    monkeypatch.setattr(Image.Image, "save", trace_save)
    owner = asyncio.create_task(inst._render_table_as_image(first))
    async with asyncio.TaskGroup() as group:
        try:
            await asyncio.wait_for(measuring.wait(), 5)
            owner.cancel()  # no other waiter yet; the worker still owns the slot/key
            with pytest.raises(asyncio.CancelledError):
                await owner
            same = [group.create_task(peer._render_table_as_image(first)) for _ in range(3)]
            other = group.create_task(inst._render_table_as_image(second))
            await asyncio.sleep(0)  # all four hit the cold cache while the planner is blocked
            assert plans == [plans[0]] and plans[0] != loop_thread
            assert not encodes and not uploads and not list(tmp_path.iterdir())
        finally:
            release.set()

    results = [task.result() for task in [*same, other]]
    assert all(results)
    paths = [Path(result) for result in results if result is not None]
    assert paths[:3] == [inst._table_cache_path(first, _pillow_cache_key(first))] * 3
    assert paths[3] == inst._table_cache_path(second, _pillow_cache_key(second)) != paths[0]
    assert len(plans) == len(encodes) == 2 and plans == encodes
    assert set(tmp_path.iterdir()) == set(paths)
    assert sorted(uploads) == sorted((p, hashlib.sha256(p.read_bytes()).hexdigest()) for p in paths)
    assert await inst._render_table_as_image(first) == str(paths[0])
    assert len(plans) == len(encodes) == 2


@pytest.mark.asyncio
async def test_pillow_burst_drops_unwanted_jobs_and_sends_overflow_as_text(
    monkeypatch, tmp_path, offline_pillow_send,
):
    inst, uploads = _cold_pillow(monkeypatch, tmp_path)
    template, _ = _observatory_comparison(5, 11)

    def table(i):
        return [template[0].replace("Площадка", f"Павильон {i}"), *template[1:]]

    loop = asyncio.get_running_loop()
    ready, release = asyncio.Event(), threading.Event()
    started = []
    render = tr.TableRendererMixin._render_pillow_png

    def trace(self, rows, ncols, path):
        started.append(path)
        if len(started) == 1:
            loop.call_soon_threadsafe(ready.set)
            assert release.wait(10), "Pillow worker was not released"
        return render(self, rows, ncols, path)

    async def cancel(*tasks):
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        assert all(isinstance(result, asyncio.CancelledError) for result in results)

    monkeypatch.setattr(tr.TableRendererMixin, "_render_pillow_png", trace)
    async with asyncio.TaskGroup() as group:
        def request(i):
            return group.create_task(inst._render_table_as_image(table(i)))

        active = request(0)
        try:
            await asyncio.wait_for(ready.wait(), 5)
            active_peer = request(0)
            keep, keep_peer = request(1), request(1)
            drop, drop_peer = request(2), request(2)
            burst = [request(i) for i in (3, 4)]
            await asyncio.sleep(0)  # four distinct keys queued while Pillow is blocked
            for i in range(5, 12):
                requests, images = await asyncio.wait_for(offline_pillow_send(table(i)), 1)
                assert requests and not images
                assert all(path == "/messages" and "attachments" not in body for path, body in requests)
                assert f"Павильон {i}" in requests[0][1]["text"]
                requests.clear()
            await cancel(active_peer, keep_peer, drop, drop_peer, *burst)
            fresh = request(12)
            await asyncio.sleep(0)
            assert not fresh.done()
            assert not uploads and not list(tmp_path.iterdir())
        finally:
            release.set()
            # Also flush the worker if an assertion fails, before undoing the patch.
            await asyncio.wrap_future(tr._PILLOW_WORKER.submit(lambda: None))

    expected = [inst._table_cache_path(table(i), _pillow_cache_key(table(i))) for i in (0, 1, 12)]
    assert [active.result(), keep.result(), fresh.result()] == list(map(str, expected))
    assert started == expected
    assert set(tmp_path.iterdir()) == {path for path, _ in uploads} == set(expected)
    assert len(uploads) == 3


@pytest.mark.asyncio
async def test_pillow_cache_publish_failure_cleans_temp_and_can_retry(monkeypatch, tmp_path):
    inst, uploads = _cold_pillow(monkeypatch, tmp_path)
    lines, _ = _observatory_comparison(5, 11)
    final = inst._table_cache_path(lines, _pillow_cache_key(lines))
    replace = Path.replace
    digests = []

    def publish(source, target):
        assert not final.exists() and target == final
        assert source.parent == final.parent and source != final
        with Image.open(source) as png:
            assert png.format == "PNG"
            png.load()
        digests.append(hashlib.sha256(source.read_bytes()).hexdigest())
        if len(digests) == 1:
            raise OSError("injected replace failure")
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", publish)
    assert await inst._render_table_as_image(lines) is None
    assert not uploads and not list(tmp_path.iterdir())
    assert await inst._render_table_as_image(lines) == str(final)
    assert len(digests) == 2 and digests[0] == digests[1]
    assert uploads == [(final, digests[1])]
    assert list(tmp_path.iterdir()) == [final]


def _resolve_pillow_fonts():
    """The (regular, bold, italic, mono) tuple the Pillow branch would pick."""
    return tr.TableRendererMixin._pillow_font_tuple(36, 40)


def _has_cyrillic(font) -> bool:
    """True when the face has a real ``Щ`` glyph (missing glyphs draw nothing)."""
    return font.getmask("Щ").getbbox() is not None


def test_pillow_fonts_render_cyrillic():
    fonts = _resolve_pillow_fonts()
    assert fonts is not None and fonts[0] is not None, "no Cyrillic-capable font found"
    for font in fonts:
        assert _has_cyrillic(font), f"{font.path} lacks Cyrillic"


def test_pillow_png_is_large_and_decodable(monkeypatch, tmp_path):
    out = _pillow_render(monkeypatch, tmp_path)
    with Image.open(out) as im:
        assert im.format == "PNG"
        # 2x scale: the two-row sample table must be far above the old 18 px look.
        assert im.width >= 1000
        assert im.height >= 200


CANARY_TABLE = [
    "| Инструмент | Окружение |",
    "|---|---|",
    "| **Telegram MCP** v3.3.50 · Python 3.13 | `~/.hermes/local-runtime/telegram-mcp-v3.3.50/.venv` |",
    "| **Scrapling** 0.5.2 · Python 3.11 | `~/.hermes/local-runtime/scrapling/venv` |",
]


def test_pillow_preview_matches_canary_type_scale(monkeypatch, tmp_path):
    """At 360px, the rendered mono must match the approved canary scale."""
    import os
    import shutil

    calls = []
    text = ImageDraw.ImageDraw.text

    def trace(draw, xy, value, *args, **kwargs):
        calls.append((value, kwargs["font"]))
        return text(draw, xy, value, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", trace)
    monkeypatch.setattr(tr, "_pillow_can_preserve_text", lambda _rows: True)
    out = _pillow_render(monkeypatch, tmp_path, CANARY_TABLE)
    with Image.open(out) as im:
        mono = next(face for value, face in calls if value.startswith("~/"))
        assert mono.size * 360 / im.width >= 45 * 360 / 1440, im.size
    pieces = [value for value, face in calls if face is mono]
    # Where the pieces break depends on the face (Menlo vs DejaVu); what must
    # hold is that every character of every code span is drawn, in order.
    spans = "".join(re.findall(r"`([^`]+)`", "\n".join(CANARY_TABLE)))
    assert "".join(pieces) == spans and len(pieces) >= 2
    if dump := os.environ.get("CANARY_TABLE_DUMP"):
        with Path(dump).open("xb") as file, out.open("rb") as source:
            shutil.copyfileobj(source, file)


@pytest.mark.parametrize("ncols", [4, 5, 12])
def test_wide_pillow_table_stays_within_limits_without_losing_cell_content(monkeypatch, tmp_path, ncols):
    paths = [f"~/local-runtime/{chr(65 + i) * 24}/.venv/bin/python" for i in range(ncols)]
    lines = [
        "| " + " | ".join(f"Колонка {i + 1}" for i in range(ncols)) + " |",
        "|" + "---|" * ncols,
        "| " + " | ".join(f"`{path}`" for path in paths) + " |",
    ]
    text = ImageDraw.ImageDraw.text
    line = ImageDraw.ImageDraw.line
    pieces = []
    dividers = []

    def trace_text(draw, xy, value, *args, **kwargs):
        if kwargs.get("fill") == "#0f172a":
            font = kwargs["font"]
            pieces.append((xy, value, font.size, draw.textbbox(xy, value, font=font)))
        return text(draw, xy, value, *args, **kwargs)

    def trace_line(draw, xy, *args, **kwargs):
        (x0, y0), (x1, y1) = xy
        if x0 == x1:
            dividers.append((x0, y0, y1))
        return line(draw, xy, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", trace_text)
    monkeypatch.setattr(ImageDraw.ImageDraw, "line", trace_line)
    out = _pillow_render(monkeypatch, tmp_path, lines)
    with Image.open(out) as im:
        assert im.width <= 3600 and im.height <= 7680, im.size
        im.load()
        remaining = iter(pieces)
        for path in paths:
            drawn = ""
            while len(drawn) < len(path):
                (x, y), value, size, (left, top, right, bottom) = next(remaining)
                assert size == 40
                edge = min(edge for edge, y0, y1 in dividers if edge > x and y0 <= y < y1)
                assert 0 <= left < right <= edge - 8
                assert 0 <= top < bottom <= im.height
                drawn += value
            assert drawn == path
        assert next(remaining, None) is None


REAL_TABLE = [
    "| Инструмент | Версия | Окружение |",
    "|---|---|---|",
    "| Telegram MCP | v3.3.50 | `~/.hermes/local-runtime/telegram-mcp-v3.3.50/.venv` |",
    "| Scrapling | 0.4.1 | `~/.hermes/local-runtime/scrapling/venv` |",
    "| Hermes gateway | 8642 | `~/.hermes/hermes-agent/venv` (Python 3.13, без Playwright) |",
    "| Koinju MCP | OAuth | `https://mcp.koinju.io/mcp` |",
]


def test_real_table_renders_at_2x(monkeypatch, tmp_path):
    """The 2026-12-01 sample table: wide canvas, real pixels, not a blank sheet."""
    import os

    out = tmp_path / "real.png"
    if os.environ.get("TABLE_DUMP"):
        out = Path(os.environ["TABLE_DUMP"])
        assert not out.exists(), "TABLE_DUMP must be a new path to exercise layout"
    inst = _renderer()

    async def fake_upload(file_path, media_type):
        return "token"

    inst._upload = fake_upload
    inst._table_cache_path = lambda table_lines, engine: out
    monkeypatch.setattr(tr, "render_html_to_png", _no_cdp)
    assert adapter.asyncio.run(inst._render_table_as_image(REAL_TABLE)) == "token"
    if reference := os.environ.get("TABLE_REFERENCE_PNG"):
        # Opt-in because the accepted file was rendered with macOS fonts.
        assert out.read_bytes() == Path(reference).read_bytes()
    with Image.open(out) as im:
        im = im.convert("L")
        assert im.width <= 1200, im.size  # PNG fits the 360px preview type budget
        # Non-background pixels must dominate: a blank sheet means glyphs failed.
        hist = im.histogram()
        dark = sum(hist[:128])
        assert dark > im.width * im.height * 0.05, f"only {dark} dark px"


LONG_MONO = "`" + "~/.hermes/local-runtime/telegram-mcp-v3.3.50/.venv/bin/python" + "`"


def test_broken_mono_word_is_not_letter_spaced_or_clipped(monkeypatch, tmp_path):
    """Regression: per-character tokens made the draw loop add a space after
    every character, so a wrapped path was drawn ~2x wide and clipped by the
    canvas edge (half of the path silently vanished)."""
    out = tmp_path / "mono.png"
    inst = _renderer()

    async def fake_upload(file_path, media_type):
        return "token"

    inst._upload = fake_upload
    inst._table_cache_path = lambda table_lines, engine: out
    monkeypatch.setattr(tr, "render_html_to_png", _no_cdp)
    lines = ["| Путь |", "|---|", f"| {LONG_MONO} |"]
    assert adapter.asyncio.run(inst._render_table_as_image(lines)) == "token"

    rgb = Image.open(out).convert("RGB")
    W, H = rgb.size
    # Right border is drawn at x in [W-2, W). Text must keep the cell padding
    # (22 px) away from it; a letter-spaced overflow would touch the edge.
    border_x = W - 2
    raw = rgb.tobytes()  # RGB, 3 bytes per pixel, row-major
    HDR_BG = (0x1E, 0x29, 0x3B)  # header band is dark; exclude it from "text"
    text_x = []
    for y in range(H):
        row = y * W * 3
        for x in range(border_x):
            i = row + x * 3
            px = (raw[i], raw[i + 1], raw[i + 2])
            if px != HDR_BG and sum(px) < 300:
                text_x.append(x)
    assert text_x, "no text drawn"
    gap = border_x - max(text_x)
    assert gap >= 11, f"text runs to within {gap}px of the right border (clipped?)"


def test_squeezed_column_keeps_header_word_on_one_line(monkeypatch, tmp_path):
    """A column narrowed by a long neighbour must not split its header word.

    Live 2026-12-02: ``Инструмент`` came out as ``Инструмен`` + ``т`` because the
    shrink step treated the first column as wide and cut it below the bold
    header's own width. Checked through the draw calls so it holds for any
    face; the code spans must still be drawn whole and in order.
    """
    calls = []
    text = ImageDraw.ImageDraw.text

    def trace(draw, xy, value, *args, **kwargs):
        calls.append((value, kwargs["font"], xy[1], kwargs["fill"]))
        return text(draw, xy, value, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", trace)
    _pillow_render(monkeypatch, tmp_path, REAL_TABLE)
    headers = [(y, value) for value, _, y, fill in calls if fill == "#ffffff"]
    assert [value for _, value in headers] == ["Инструмент", "Версия", "Окружение"]
    assert len({y for y, _ in headers}) == 1  # the header stays on one line
    mono = next(face for value, face, _, _ in calls if value.startswith("~/"))
    spans = "".join(re.findall(r"`([^`]+)`", "\n".join(REAL_TABLE)))
    assert "".join(value for value, face, _, _ in calls if face is mono) == spans


@pytest.mark.asyncio
async def test_reclaim_never_makes_the_table_taller(offline_pillow_send):
    """Reclaimed slack must not add lines to repeated short rows."""
    lines = ["| Note | Path |", "|---|---|", "| we use it at our lab | `" + "X" * 36 + "` |"]
    lines += ["| we use it at work | - |"] * 60
    _, uploads = await offline_pillow_send(lines)
    assert len(uploads) == 1  # the plain allocation renders 1199×5380
    assert uploads[0][1] <= 6000, uploads


@pytest.mark.asyncio
async def test_header_floor_can_use_wider_compact_canvas(offline_pillow_send):
    """A wider compact plan can fit before retrying at 1200px with plain floors."""
    code = "`" + "X" * 21 + "`"
    lines = ["| Configuration | B | C | D |", "|---|---|---|---|"]
    lines += [f"| Yes | {code} | {code} | {code} |"] * 45
    _, uploads = await offline_pillow_send(lines)
    ((width, height),) = uploads
    assert width <= 2400 and height <= 7680, uploads


@pytest.mark.asyncio
async def test_shaped_code_span_wraps_like_the_exact_walk(monkeypatch, offline_pillow_send):
    monkeypatch.setattr(tr, "_pillow_can_preserve_text", lambda _rows: True)
    """Under RAQM a combining mark adds no advance, so per-character advances
    are not additive; the wrap must then measure every step (as before) instead
    of trusting the sum, which would add a line per cell and push the table to
    text. Shaping is simulated so the test runs on non-RAQM Pillow too."""
    real = ImageDraw.ImageDraw.textlength

    def shaped(self, text, *args, **kwargs):
        if "\u0301" in text:
            if text == "\u0301":  # a lone mark still takes an advance
                return real(self, "a", *args, **kwargs)
            return real(self, text.replace("\u0301", ""), *args, **kwargs)
        return real(self, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "textlength", shaped)
    cell = "`" + "a\u0301" * 49 + "`"
    lines = ["| Name |", "|---|", *(f"| {cell} |" for _ in range(50))]
    _, uploads = await offline_pillow_send(lines)
    assert len(uploads) == 1  # two lines per cell: 1200×6688
    assert uploads[0][1] <= 7680, uploads


def test_proportional_long_word_is_measured_at_every_step(monkeypatch, tmp_path):
    """Kerning can cancel across a word while moving where a prefix fits, so
    only the monospace code face may trust per-character advances."""
    calls = []
    real = ImageDraw.ImageDraw.textlength

    def counting(self, text, *args, **kwargs):
        if "W" in text and len(text) > 1:
            calls.append(len(text))
        return real(self, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "textlength", counting)
    _pillow_render(monkeypatch, tmp_path, ["| Name |", "|---|", f"| {'W' * 90} |"])
    # The exact walk measures each distinct growing prefix up to the first
    # overflow. Repeated prefixes at the same face/size can reuse a measure.
    font, *_ = tr.TableRendererMixin._pillow_font_tuple(44, 46)
    cap = 1200 - 2 * 2 - (2 * 18 + 4)  # one column, excluding borders and padding
    first_overflow = next(n for n in range(2, 91) if font.getlength("W" * n) > cap)
    assert set(range(2, first_overflow + 1)) <= set(calls), calls
