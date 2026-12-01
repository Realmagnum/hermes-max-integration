"""Core-free probe: concurrent first module generations share four I/O slots."""
import importlib.util
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    # Do not import upload_stream before the barrier: exercise first publication,
    # not just concurrent reads of an already initialized singleton.
    count = 16
    barrier = threading.Barrier(count)

    def load(index):
        spec = importlib.util.spec_from_file_location(
            f"mixins._limiter_probe_{index}", ROOT / "mixins/upload_stream.py")
        module = importlib.util.module_from_spec(spec)
        barrier.wait(timeout=10)
        spec.loader.exec_module(module)
        return module

    with ThreadPoolExecutor(max_workers=count) as pool:
        modules = list(pool.map(load, range(count)))
    assert len({id(module._IO_SLOTS) for module in modules}) == 1
    gate = threading.Event()
    workers = []
    try:
        for module in modules[:4]:
            workers.append(module._start_owned(lambda: gate.wait(10), "max-upload-probe"))
        for module in modules:
            try:
                module._start_owned(lambda: None, "max-upload-unexpected")
            except OSError as exc:
                assert "capacity exhausted" in str(exc)
            else:
                raise AssertionError("generation admitted a fifth worker")
    finally:
        gate.set()
        for worker in workers:
            worker.join(timeout=5)
            assert not worker.is_alive()
    slots = modules[-1]._IO_SLOTS
    acquired = [slots.acquire(blocking=False) for _ in range(4)]
    try:
        assert all(acquired) and not slots.acquire(blocking=False)
    finally:
        for value in acquired:
            if value:
                slots.release()
    print(json.dumps({"concurrent_generations": count, "global_capacity": 4,
                      "late_ownership_restored": True}))


if __name__ == "__main__":
    main()
