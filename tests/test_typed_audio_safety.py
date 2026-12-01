"""Generated audio is checked again before any upload."""
import json
from unittest.mock import AsyncMock

import pytest

import adapter


@pytest.mark.asyncio
async def test_normalized_audio_rechecked_before_upload(tmp_path, monkeypatch, max_api):
    from agent import file_safety
    from max import attachment_tool
    from max.mixins import media_upload

    source = tmp_path / "speech.wav"
    source.write_bytes(b"RIFF0000WAVE")
    generated = tmp_path / "speech.ogg"
    generated.write_bytes(b"OggSfixture")
    checked = []

    def safety(path):
        checked.append(path)
        if path == str(generated):
            raise ValueError("Generated artifact blocked")

    monkeypatch.setattr(file_safety, "raise_if_read_blocked", safety)
    monkeypatch.setattr(media_upload, "normalize_audio_for_max", lambda _, **kw: str(generated))
    upload = AsyncMock(return_value="must-not-upload")
    monkeypatch.setattr(adapter.MaxAdapter, "_upload", upload)
    monkeypatch.setattr(attachment_tool.httpx, "AsyncClient", lambda **kw: max_api.client())
    result = json.loads(await attachment_tool.send_to_resolved(
        {"attachments": [{"type": "audio", "path": str(source)}]}, "user:42", "fixture"))
    assert "error" in result
    assert checked == [str(source), str(generated)]
    upload.assert_not_awaited()
    assert not max_api.requests
