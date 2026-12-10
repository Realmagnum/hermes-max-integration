"""Private conversion artifacts outlive workers, but never the operation."""
import asyncio
import threading
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import adapter


@pytest.mark.asyncio
async def test_cancelled_conversion_keeps_directory_until_worker_exits(tmp_path, monkeypatch, max_api):
    from max import attachment_tool
    from max.mixins import media_upload

    source = tmp_path / "speech.wav"
    source.write_bytes(b"RIFF0000WAVE")
    entered, release = threading.Event(), threading.Event()
    output = []

    def normalize(path, *, output_dir):
        output.append(Path(output_dir))
        entered.set()
        assert release.wait(5)
        artifact = Path(output_dir) / "normalized.ogg"
        artifact.write_bytes(b"OggSfixture")
        return str(artifact)

    monkeypatch.setattr(media_upload, "normalize_audio_for_max", normalize)
    upload = AsyncMock(return_value="must-not-upload")
    monkeypatch.setattr(adapter.MaxAdapter, "_upload", upload)
    monkeypatch.setattr(attachment_tool.httpx, "AsyncClient", lambda **kw: max_api.client())
    task = asyncio.create_task(attachment_tool.send_to_resolved(
        {"attachments": [{"type": "audio", "path": str(source)}]}, "user:42", "fixture"))
    try:
        async with asyncio.timeout(3):
            while not entered.is_set():
                await asyncio.sleep(.005)
        task.cancel()
        await asyncio.sleep(.02)
        assert not task.done()
        assert output[0].is_dir()
        task.cancel()  # Repeated cancellation must not abandon worker ownership.
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not output[0].exists()
    upload.assert_not_awaited()
    assert not max_api.requests


@pytest.mark.asyncio
async def test_typed_conversion_does_not_follow_sibling_symlink(tmp_path, monkeypatch, max_api):
    from max import attachment_tool
    from max.mixins import media_upload

    source = tmp_path / "speech.wav"
    source.write_bytes(b"RIFF0000WAVE")
    victim = tmp_path / "unrelated"
    victim.write_bytes(b"KEEP")
    sibling = source.with_suffix(".ogg")
    sibling.symlink_to(victim)
    artifacts = []

    def transcode(src, dst):
        Path(dst).write_bytes(b"OggSconverted")
        return True

    async def upload(path, kind):
        artifacts.append(Path(path))
        assert Path(path).read_bytes() == b"OggSconverted"
        assert kind == "audio"
        # No token: upload failure must also clean up.

    monkeypatch.setattr(media_upload, "_transcode_to_opus_ogg", transcode)
    monkeypatch.setattr(adapter.MaxAdapter, "_upload", lambda self, path, kind: upload(path, kind))
    monkeypatch.setattr(attachment_tool.httpx, "AsyncClient", lambda **kw: max_api.client())
    await attachment_tool.send_to_resolved(
        {"attachments": [{"type": "audio", "path": str(source)}]}, "user:42", "fixture")
    assert sibling.is_symlink() and victim.read_bytes() == b"KEEP"
    assert artifacts and not artifacts[0].parent.exists()
    assert not max_api.requests
