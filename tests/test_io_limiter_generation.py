"""Global disk capacity survives real Core package eviction and late cleanup."""
import asyncio
import importlib
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from hermes_cli.plugins_loader import PluginLoaderMixin

ROOT = Path(__file__).resolve().parents[1]


def load_stream():
    loader = PluginLoaderMixin()
    loader.scope_key = "reload-limiter-regression"
    plugin = loader._load_directory_module(
        SimpleNamespace(path=ROOT, key="max-platform", name="max-platform"))
    return importlib.import_module(plugin.__name__ + ".mixins.upload_stream")


async def wait_for(predicate):
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(.005)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["admission", "open", "read", "close"])
async def test_core_reload_keeps_cancelled_workers_global(stage, tmp_path, monkeypatch):
    old = load_stream()
    source = tmp_path / "finite.bin"
    source.write_bytes(b"fixture")
    admitted = old.check_upload(str(source), "file")
    gates = [threading.Event() for _ in range(4)]
    entered = []
    lock = threading.Lock()
    threads = []
    tasks = []
    owner, attr = {
        "admission": (old, "check_upload"), "open": (old, "_open_file"),
        "read": (old.os, "read"), "close": (old.os, "close"),
    }[stage]
    original = getattr(owner, attr)

    def blocked(*args, **kwargs):
        with lock:
            index = len(entered)
            entered.append(threading.current_thread())
        assert gates[index].wait(10), "test did not release blocked I/O"
        return original(*args, **kwargs)

    class Writer:
        async def write(self, chunk):
            pass

    monkeypatch.setattr(owner, attr, blocked)
    try:
        for _ in range(4):
            if stage == "admission":
                task = asyncio.create_task(old.async_check_upload(str(source), "file"))
            else:
                task = asyncio.create_task(old.FilePayload(str(source), admitted).write(Writer()))
            tasks.append(task)
        await wait_for(lambda: len(entered) == 4)
        for task in tasks:
            task.cancel()
        # Close can already be blocked after a successful final read. Either way,
        # caller completion must not release the worker's still-owned capacity.
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 1)
        fresh = load_stream()
        newest = load_stream()
        assert old is not fresh and fresh is not newest
        assert old.__name__ == fresh.__name__ == newest.__name__
        assert sys.modules[old.__name__] is newest
        assert old._IO_SLOTS is fresh._IO_SLOTS is newest._IO_SLOTS
        for generation in (old, fresh, newest):
            with pytest.raises(OSError, match="capacity exhausted"):
                generation._start_owned(lambda: None, "max-upload-unexpected")

        # One old worker, not reload/cancellation, restores exactly one slot.
        gates[0].set()
        await wait_for(lambda: not entered[0].is_alive())
        hold = threading.Event()
        thread = newest._start_owned(lambda: hold.wait(10), "max-upload-replacement")
        threads.append((thread, hold))
        with pytest.raises(OSError, match="capacity exhausted"):
            fresh._start_owned(lambda: None, "max-upload-unexpected")
    finally:
        for gate in gates:
            gate.set()
        for thread, hold in threads:
            hold.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await wait_for(lambda: all(not t.is_alive() for t in entered)
                       and all(not t.is_alive() for t, _ in threads))
    acquired = [old._IO_SLOTS.acquire(blocking=False) for _ in range(4)]
    try:
        assert all(acquired)
        assert not old._IO_SLOTS.acquire(blocking=False)
    finally:
        for value in acquired:
            if value:
                old._IO_SLOTS.release()
