"""Worker/parent ownership transitions remain exclusive on partial launch faults."""
import threading

import pytest
from max.mixins import upload_stream as stream


@pytest.mark.parametrize("claimed", [False, True])
def test_start_raises_before_or_after_worker_claim(monkeypatch, claimed):
    slots = threading.BoundedSemaphore(4)
    monkeypatch.setattr(stream, "_IO_SLOTS", slots)
    real_thread = threading.Thread
    entered, release = threading.Event(), threading.Event()
    launched = []
    pending = []
    targets = []

    def target():
        targets.append(True)
        entered.set()
        assert release.wait(5)

    class PartialThread:
        def __init__(self, *, target, **kwargs):
            self.target = target
            pending.append(target)

        def start(self):
            if claimed:
                thread = real_thread(target=self.target, daemon=True)
                launched.append(thread)
                thread.start()
                assert entered.wait(5)
            raise RuntimeError("partial launch")

    monkeypatch.setattr(stream.threading, "Thread", PartialThread)
    try:
        with pytest.raises(OSError, match="Unable to start"):
            stream._start_owned(target, "max-upload-start-fault")
        expected = 3 if claimed else 4
        acquired = [slots.acquire(blocking=False) for _ in range(expected)]
        try:
            assert all(acquired) and not slots.acquire(blocking=False)
        finally:
            for value in acquired:
                if value:
                    slots.release()
    finally:
        release.set()
        for thread in launched:
            thread.join(timeout=5)
            assert not thread.is_alive()
    if not claimed:
        # A delayed thread entry after parent rollback must do no I/O and must
        # not release again. Invoke the saved entry point deterministically.
        pending[0]()
    assert bool(targets) is claimed
    assert all(slots.acquire(blocking=False) for _ in range(4))
    assert not slots.acquire(blocking=False)
    for _ in range(4):
        slots.release()
