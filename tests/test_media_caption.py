"""Fallback captions and scoped public response transformation."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from max.media_caption import media_caption, promote_bare_media_paths, transform_max_media_output

import adapter


@pytest.mark.parametrize("text,path,name,expected", [
    (None, "/private/report.pdf", None, "report.pdf"),
    (" \n", r"C:\private\отчёт.pdf", None, "отчёт.pdf"),
    (None, "/private/internal.bin", "download.pdf", "download.pdf"),
    (None, None, None, "File"),
    (None, "/private/", None, "File"),
    (None, "..", None, "File"),
    ("  Authored text\n", "/private/a.pdf", None, "  Authored text\n"),
])
def test_caption_contract(text, path, name, expected):
    assert media_caption(text, path, name) == expected


@pytest.mark.parametrize("platform,text", [
    ("telegram", "MEDIA:/tmp/file.pdf"),
    ("", "MEDIA:/tmp/file.pdf"),
    ("max", "Here MEDIA:/tmp/file.pdf"),
    ("max", "Plain text"),
])
def test_transform_preserves_unrelated_responses(platform, text):
    assert transform_max_media_output(text, platform) is None


def test_transform_keeps_media_descriptors_and_is_idempotent():
    from gateway.platforms.base import BasePlatformAdapter
    original = "MEDIA:/tmp/report.pdf\nMEDIA:/tmp/second.png"
    transformed = transform_max_media_output(original, "max")
    original_files, _ = BasePlatformAdapter.extract_media(original)
    files, text = BasePlatformAdapter.extract_media(transformed)
    assert files == original_files
    assert text.strip() == "report.pdf"
    assert transform_max_media_output(transformed, "max") is None


@pytest.mark.parametrize("template,expected", [
    ("{path}", "MEDIA:{path}"),
    ("Вот скриншот:\n{path}", "Вот скриншот:\nMEDIA:{path}"),
    ("Посмотри {path} и скажи", "Посмотри {path} и скажи"),
    ("`{path}`", "`{path}`"),
    ("{path}\nвторая строка", "MEDIA:{path}\nвторая строка"),
])
def test_promote_rewrites_only_a_lone_media_line(tmp_path, template, expected):
    """Only a path that is alone on its line becomes a MEDIA: marker."""
    path = str(tmp_path / "photo.jpg")
    path_file = tmp_path / "photo.jpg"
    path_file.write_bytes(b"fixture")
    assert promote_bare_media_paths(template.format(path=path)) == expected.format(path=path)


def test_promote_ignores_non_media_extension_and_empty(tmp_path):
    odd = tmp_path / "archive.bin"
    odd.write_bytes(b"fixture")
    assert promote_bare_media_paths(str(odd)) == str(odd)
    assert promote_bare_media_paths("") == ""


def test_transform_promotes_bare_media_path(tmp_path):
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"fixture")
    assert promote_bare_media_paths(str(path)) == f"MEDIA:{path}"
    # Core attaches the file and the promoted marker carries the caption.
    assert transform_max_media_output(str(path), "max") == f"photo.jpg\nMEDIA:{path}"
    # Other platforms never see the rewrite.
    assert transform_max_media_output(str(path), "telegram") is None


def test_transform_returns_promoted_text_alongside_prose(tmp_path):
    path = tmp_path / "photo.png"
    path.write_bytes(b"fixture")
    transformed = transform_max_media_output(f"Вот скриншот:\n{path}", "max")
    assert transformed == f"Вот скриншот:\nMEDIA:{path}"
    # Idempotent: the tag is already there, so nothing is rewritten a second time.
    assert transform_max_media_output(transformed, "max") is None


def test_transform_ignores_missing_bare_path(tmp_path):
    missing = tmp_path / "gone.jpg"
    assert promote_bare_media_paths(str(missing)) == str(missing)
    assert transform_max_media_output(str(missing), "max") is None


def test_real_plugin_registration_exposes_output_hook(monkeypatch, tmp_path):
    from hermes_cli.plugins import PluginContext, PluginManager, PluginManifest

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    manager = PluginManager()
    adapter.register(PluginContext(PluginManifest(name="max-platform", source="user", kind="platform"), manager))
    from gateway.platform_registry import platform_registry

    hint = platform_registry.get("max").platform_hint
    assert "MEDIA:<absolute-file-path>" in hint and "FINAL reply" in hint
    assert "existing file" in hint
    assert manager.invoke_hook("transform_llm_output", response_text="MEDIA:/tmp/report.pdf", platform="max") == [
        "report.pdf\nMEDIA:/tmp/report.pdf"
    ]


@pytest.mark.asyncio
async def test_direct_upload_has_filename_and_preserves_caption(max_config):
    instance = adapter.MaxAdapter(max_config)
    instance._http_client = AsyncMock()
    instance._upload = AsyncMock(return_value="fixture-upload")
    instance.send_action = AsyncMock()
    response = MagicMock(spec=httpx.Response)
    response.json.return_value = {"message": {"body": {"mid": "fixture"}}}
    instance._http_client.post.return_value = response
    for caption, expected in [("", "report.pdf"), ("Authored", "Authored")]:
        result = await instance._upload_send("user:42", "/tmp/report.pdf", "file", caption, None)
        assert result.success
        assert instance._http_client.post.call_args.kwargs["json"]["text"] == expected


@pytest.mark.asyncio
async def test_document_explicit_filename(max_config):
    instance = adapter.MaxAdapter(max_config)
    instance._upload_send = AsyncMock()
    await instance.send_document("user:42", "/tmp/internal.bin", file_name="report.pdf")
    assert instance._upload_send.call_args.args[3] == "report.pdf"
