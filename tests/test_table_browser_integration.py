"""Optional real-Chromium smoke for the CDP renderer; no external messages."""

import asyncio
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from max.mixins import table_renderer
from max.mixins.table_cdp import render_html_to_png
from max.mixins.table_layout import build_table_html
from PIL import Image

import adapter


@pytest.mark.skipif(not os.getenv("MAX_TEST_CHROMIUM"), reason="set MAX_TEST_CHROMIUM to an isolated Chromium executable")
@pytest.mark.parametrize("layout", ["table", "cards"])
def test_real_chromium_renders_and_blocks_remote_resources(layout, tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=render_html_to_png.__module__)
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"unexpected")

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/probe"
        local_file = Path(tmp_path) / "private-red.png"
        Image.new("RGB", (40, 40), (255, 0, 0)).save(local_file)
        rows = [["Задача", "Комментарий"], ["Проверка ✅", "Длинный текст для проверки"]]
        document = build_table_html(rows, 2, layout).replace(
            "</main>", f'<img src="{url}"><img src="{local_file.as_uri()}">'
            f'<script>fetch("{url}?script")</script></main>'
        )
        output = Path(tmp_path) / f"{layout}.png"
        assert asyncio.run(render_html_to_png(document, output, browser_path=os.environ["MAX_TEST_CHROMIUM"], timeout=25))
        with Image.open(output) as image:
            image.verify()
        with Image.open(output) as image:
            colors = image.convert("RGB").getcolors(maxcolors=1_000_000)
            assert colors is not None
            assert all(color != (255, 0, 0) for _, color in colors)
        assert requests == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.mark.skipif(not os.getenv("MAX_TEST_CHROMIUM"), reason="set MAX_TEST_CHROMIUM to an isolated Chromium executable")
@pytest.mark.parametrize("mode, expected", [("auto", "table"), ("table", "table"), ("cards", "cards")])
def test_adapter_entrypoint_renders_requested_layout_with_real_chromium(mode, expected, monkeypatch, tmp_path):
    instance = object.__new__(adapter.MaxAdapter)
    instance._table_image_dir = tmp_path
    instance._table_layout = mode
    instance._upload = AsyncMock(return_value="test-upload-token")
    rendered_layouts = []

    async def render(document, path):
        rendered_layouts.append("cards" if 'data-layout="cards"' in document else "table")
        return await render_html_to_png(document, path, browser_path=os.environ["MAX_TEST_CHROMIUM"], timeout=25)

    monkeypatch.setattr(table_renderer, "render_html_to_png", render)
    lines = ["| Город | Мест | Статус |", "|---|---|---|", "| Казань | 2 | Свободно |"]
    assert asyncio.run(instance._render_table_as_image(lines)) == "test-upload-token"
    assert rendered_layouts == [expected]
    path = Path(instance._upload.await_args.args[0])
    with Image.open(path) as image:
        image.verify()


@pytest.mark.skipif(not os.getenv("MAX_TEST_CHROMIUM"), reason="set MAX_TEST_CHROMIUM to an isolated Chromium executable")
def test_parallel_renders_are_independent(tmp_path):
    browser = os.environ["MAX_TEST_CHROMIUM"]
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    html1 = build_table_html([["Name", "Value"], ["Alpha", "one"]], 2, "table")
    html2 = build_table_html([["Name", "Value"], ["Beta", "a different value"]], 2, "cards")

    async def render_both():
        return await asyncio.gather(
            render_html_to_png(html1, first, browser_path=browser, timeout=25),
            render_html_to_png(html2, second, browser_path=browser, timeout=25),
        )

    assert asyncio.run(render_both()) == [True, True]
    assert first.read_bytes() != second.read_bytes()
    for path in (first, second):
        with Image.open(path) as image:
            image.verify()

@pytest.mark.skipif(not os.getenv('MAX_TEST_CHROMIUM'), reason='requires real Chromium')
def test_card_title_wraps_long_unbroken_content_and_rejects_oversize(tmp_path):
    browser = os.environ['MAX_TEST_CHROMIUM']
    short = build_table_html([['Название'], ['Я' * 20]], 1, 'cards')
    long = build_table_html([['Название'], ['Я' * 800]], 1, 'cards')
    small_path, long_path = tmp_path / 'short.png', tmp_path / 'long.png'
    assert asyncio.run(render_html_to_png(short, small_path, browser_path=browser, timeout=25))
    assert asyncio.run(render_html_to_png(long, long_path, browser_path=browser, timeout=25))
    with Image.open(small_path) as small, Image.open(long_path) as wrapped:
        assert wrapped.width <= 840
        assert wrapped.height > small.height * 3
    oversize = build_table_html([['Название'], ['Я' * 33000]], 1, 'cards')
    oversized_path = tmp_path / 'oversize.png'
    assert not asyncio.run(render_html_to_png(oversize, oversized_path, browser_path=browser, timeout=25))
    assert not oversized_path.exists()
