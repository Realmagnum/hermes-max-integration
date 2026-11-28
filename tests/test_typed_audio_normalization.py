"""Typed tool and host sender must prepare audio before uploading it."""
import json
from unittest.mock import AsyncMock

import pytest

import adapter


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["tool", "host"])
@pytest.mark.parametrize("container", ["wav", "flac", "m4a", "mp3", "ogg"])
async def test_typed_audio_normalizes_before_upload(entry, container, tmp_path, monkeypatch, max_api):
    from max import attachment_tool
    from max.mixins import media_upload

    headers = {"wav": b"RIFF0000WAVE", "flac": b"fLaC00000000",
               "m4a": b"0000ftyp0000", "mp3": b"ID3fixture00", "ogg": b"OggSfixture0"}
    source = tmp_path / f"speech.{container}"
    source.write_bytes(headers[container])
    sibling = source.with_suffix(".ogg")
    if container != "ogg":
        sibling.write_bytes(b"KEEP EXISTING SIBLING")
    calls = []

    def transcode(src, dst):
        calls.append((src, dst))
        assert src == str(source)
        from pathlib import Path
        assert Path(dst).name == "normalized.ogg"
        assert Path(dst).parent != source.parent
        Path(dst).write_bytes(b"OggSconverted")
        return True

    monkeypatch.setattr(media_upload, "_transcode_to_opus_ogg", transcode)
    upload = AsyncMock(return_value="fixture-token")
    monkeypatch.setattr(adapter.MaxAdapter, "_upload", upload)
    monkeypatch.setattr(attachment_tool.httpx, "AsyncClient", lambda **kw: max_api.client())
    monkeypatch.setattr(attachment_tool, "get_max_secret", lambda *a: "fixture")
    monkeypatch.setattr(attachment_tool, "get_session_env", lambda k: {
        "HERMES_SESSION_PLATFORM": "max", "HERMES_SESSION_CHAT_ID": "user:42"}.get(k, ""))
    body = {"attachments": [{"type": "audio", "path": str(source)}]}
    if entry == "tool":
        result = json.loads(await attachment_tool.send_attachments(body))
    else:
        result = json.loads(await attachment_tool.send_to_resolved(body, "user:42", "fixture"))
    assert result["success"], result
    converted = container in {"wav", "flac", "m4a"}
    upload.assert_awaited_once_with(calls[0][1] if converted else str(source), "audio")
    assert len(calls) == int(converted)
    if container != "ogg":
        assert sibling.read_bytes() == b"KEEP EXISTING SIBLING"
    if converted:
        from pathlib import Path
        assert not Path(calls[0][1]).exists()
    assert source.read_bytes() == headers[container]
    assert len(max_api.calls("POST", "/messages")) == 1
