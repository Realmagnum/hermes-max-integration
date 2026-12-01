# Upload capacity across reload — Micro-Spec

Source: maintainer-authorized PR #10 follow-up. Baseline: `f3cf9ed07a339cb2a93fdb583b95e7818d984f8a`. Invariant: at most four live admission/file I/O workers per process, including cancelled callers and overlapping plugin module generations; no Core changes.

| ID | Trigger | Required result | Acceptance | Implementation | Verification |
|---|---|---|---|---|---|
| MS-UPLOAD-RELOAD-001 | Reload while four cancelled workers remain blocked in admission/open/read/close | All generations reject new workers until an actual owner exits | `tests/test_io_limiter_generation.py` with real directory loader | Implemented | Focused candidate gate |
| MS-UPLOAD-RELOAD-002 | Concurrent initial loads | One shared semaphore, never four slots per generation | `scripts/check-io-limiter-reload.py` | Implemented | Core-free probe passed |
| MS-UPLOAD-RELOAD-003 | Thread startup failure or partial launch | Exactly one owner returns each slot | `tests/test_io_limiter_startup.py`, existing thread-start tests | Implemented | Focused candidate gate |

The singleton module `_hermes_max_upload_io_state` is outside Core's evicted plugin namespace. It contains only a lock and semaphore, no credentials, profile data, queues or worker registry. `sys.modules.setdefault` publishes an initialized lock holder; initialization under that shared lock creates the semaphore exactly once. Existing workers capture that semaphore before launch and release it only on exit. Process-wide backpressure across plugin/profile aliases is intentional. Kernel calls cannot be killed: stuck owners retain slots until they return or the process exits.

Baseline review reproduced 12 simultaneously blocked workers in three generations via the actual installed Core loader. Candidate verification uses isolated fixtures, not production reloads or real MAX transfers. Supported-version exact-head CI remains the compatibility gate.
