"""Streaming admission must validate the original audio, not only converted output."""
import json
from unittest.mock import Mock

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["symlink", "oversize"])
async def test_original_audio_admitted_before_normalization(invalid, tmp_path, monkeypatch, max_api):
    from max import attachment_tool
    from max.mixins import media_upload, upload_stream

    source = tmp_path / "speech.wav"
    if invalid == "symlink":
        real = tmp_path / "real.wav"
        real.write_bytes(b"RIFF0000WAVE")
        source.symlink_to(real)
    else:
        with source.open("wb") as file:
            file.truncate(upload_stream.UPLOAD_LIMITS["audio"] + 1)
    normalize = Mock(side_effect=AssertionError("source must be rejected before conversion"))
    monkeypatch.setattr(media_upload, "normalize_audio_for_max", normalize)
    monkeypatch.setattr(attachment_tool.httpx, "AsyncClient", lambda **kw: max_api.client())
    result = json.loads(await attachment_tool.send_to_resolved(
        {"attachments": [{"type": "audio", "path": str(source)}]}, "user:42", "fixture"))
    assert "error" in result and not result.get("success")
    normalize.assert_not_called()
    assert not max_api.requests
