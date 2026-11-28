# Typed audio preparation — Micro-Spec

Source: maintainer-authorized follow-up to PR #9 review. Baseline: `c0908fad7161f7385fe5be11c8307a4998320359`. Scope: typed current-session tool and authorized host sender; no Core, authorization or retry changes.

| ID | Trigger | Required result | Acceptance | Implementation | Verification |
|---|---|---|---|---|---|
| MS-TYPED-AUDIO-001 | Local WAV/FLAC/M4A through either typed entry point | Reuse ordinary audio normalization before upload; preserve source bytes | `tests/test_typed_audio_normalization.py` | Implemented | Baseline: 6 failures, 4 passthrough controls passed |
| MS-TYPED-AUDIO-002 | Local MP3/OGG | Upload original path without transcoding | Same regression module | Implemented | Baseline controls passed |
| MS-TYPED-AUDIO-003 | Normalized artifact | Apply file safety and regular/nonempty validation before upload; transport admits resulting path | `tests/test_typed_audio_safety.py`, preparation and existing upload admission | Implemented | Candidate verification recorded below |

Typed conversion writes `normalized.ogg` inside an owned private temporary directory, retained through upload and removed afterwards; existing sibling files/symlinks are never selected as output. Normalization uses the existing ordinary route's fallback behavior if conversion fails. External MAX delivery is not part of this offline acceptance. Exact-head CI remains the supported Python/Core compatibility gate; local review regression initially ran on the reused installed Core runtime/Python 3.11, not the supported-version matrix.

Candidate verification (2026-11-28): 11 new audio/safety cases passed; attachment/tool/bridge regression group 50 passed before adding the final safety case. Ruff and documentation claims/parity/config checks passed; collection is 1071 cases. These results use the local runtime disclosed above, not a fresh Core installation.
