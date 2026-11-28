"""Original typed audio source stays linked to the generated admitted artifact."""
import hashlib
import json
import logging
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
async def test_normalized_typed_audio_final_summary(tmp_path, monkeypatch, max_api, caplog):
    from max import attachment_tool
    from max.mixins import media_upload

    caplog.set_level(logging.INFO)
    source = tmp_path / "speech.wav"
    source.write_bytes(b"RIFF0000WAVE")
    artifacts = []

    def transcode(src, dst):
        Path(dst).write_bytes(b"OggSconverted")
        artifacts.append(Path(dst))
        return True

    monkeypatch.setattr(media_upload, "_transcode_to_opus_ogg", transcode)
    monkeypatch.setattr(media_upload, "post_file", AsyncMock(return_value=(200, {})))
    monkeypatch.setattr(attachment_tool.httpx, "AsyncClient", lambda **kw: max_api.client())
    max_api.route("POST", "/uploads", json_body={"url": "https://upload.max.ru/fixture", "token": "fixture"})
    result = json.loads(await attachment_tool.send_to_resolved(
        {"attachments": [{"type": "audio", "path": str(source)}]}, "user:42", "fixture"))
    assert result["success"]
    rows = [json.loads(r.getMessage().split("MAX media: ", 1)[1]) for r in caplog.records
            if r.getMessage().startswith("MAX media: ")]
    row, = rows
    assert row["source_id"] == hashlib.sha256(
        b"max-source-path-v1\0" + os.fsencode(os.path.normcase(os.path.abspath(source)))).hexdigest()
    assert row["size"] == len(b"OggSconverted")
    assert row["file_fingerprint"]
    assert row["attempts"]["normalize"] == 1
    assert row["attempts"]["readiness"] == 1
    assert row["status"] == 200 and row["result"] == "success"
    assert artifacts and not artifacts[0].parent.exists()
