"""Windows can release Chromium child-process cache handles after taskkill."""

import asyncio
import os
import tempfile
import time
from pathlib import Path

import pytest

from mixins import table_cdp


def test_profile_cleanup_retries_transient_lock_without_touching_other_files(tmp_path):
    unrelated = tmp_path / "unrelated"
    unrelated.write_text("keep")
    profile = tempfile.TemporaryDirectory(dir=tmp_path)
    profile_path = Path(profile.name)
    (profile_path / "cache").write_text("cache")
    original = profile.cleanup
    attempts = []

    def flaky_cleanup():
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError("cache still in use")
        original()

    profile.cleanup = flaky_cleanup
    asyncio.run(table_cdp._cleanup_profile(profile, timeout=1))
    assert len(attempts) == 3
    assert not profile_path.exists()
    assert unrelated.read_text() == "keep"


def test_profile_cleanup_fails_after_bounded_retry():
    class LockedProfile:
        attempts = 0

        def cleanup(self):
            self.attempts += 1
            raise PermissionError("still locked")

    profile = LockedProfile()
    start = time.monotonic()
    with pytest.raises(PermissionError):
        asyncio.run(table_cdp._cleanup_profile(profile, timeout=0.15))
    assert profile.attempts >= 2
    assert time.monotonic() - start < 2


@pytest.mark.skipif(not os.getenv("MAX_TEST_CHROMIUM"), reason="requires isolated Chromium")
def test_repeated_real_chromium_profiles_are_removed(monkeypatch, tmp_path):
    profiles = []
    cleanup = table_cdp._cleanup_profile

    async def track_cleanup(profile, **kwargs):
        profiles.append(Path(profile.name))
        await cleanup(profile, **kwargs)

    monkeypatch.setattr(table_cdp, "_cleanup_profile", track_cleanup)

    async def render():
        return [await table_cdp.render_html_to_png(
            '<div class="wrap">Проверка</div>', tmp_path / f"{i}.png",
            browser_path=os.environ["MAX_TEST_CHROMIUM"], timeout=25,
        ) for i in range(6)]

    assert asyncio.run(render()) == [True] * 6
    assert len(profiles) == 6
    assert all(not profile.exists() for profile in profiles)
