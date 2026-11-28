# Typed destination parser — Micro-Spec

[Russian version](20261128-typed-destination-parser_RU.md)

Source: PR9 P2 review request. Baseline: `c0908fa`. Scope: explicit `max send-attachments` child process only; ordinary MAX registration and Core authorization remain unchanged.

## Contract

| ID | Trigger | Required result | Verification |
|---|---|---|---|
| P2-001 | Typed child receives `chat:-42`, `chat:42`, `user:42` or bare `42` | Public `PlatformEntry.parse_target_ref_fn` preserves the exact recipient namespace; no newer-only syntax hook | Real host CLI tests assert final HTTP recipient query |
| P2-002 | Core policy does not authorize that exact target | No HTTP send; parser never authorizes a destination | Real Core relay policy with synthetic attestation state |
| P2-003 | Malformed namespace/ID, thread suffix, non-ASCII digits or overlong ID | Resolution fails, including unresolved-reference mode; no generic/directory reinterpretation | Real registry/resolver and focused grammar tests |
| P2-004 | No typed opt-in or nonprotocol input file | No parser override | Registration scope regression |

## Implementation and evidence

`host_bridge.registration_options` installs the authoritative parser together with the typed handler only after recognizing the explicit protocol file. Grammar matches the typed sender: optional `chat:`/`user:`, optional minus, 1–20 ASCII digits. Returning the original string preserves positive chat IDs and Core's target-specific authorization; raising on malformed input prevents fallback.

2026-11-28: `tests/test_host_target_refs.py` adds 19 collected cases. Minimum Core source `d337b736aa1e8ebecfab043842d13e4a2d2f48a3`, with installed runtime dependencies reused on Python 3.11: focused target and existing host bridge suites passed, **30 passed**. This is source/API evidence, not the supported Python CI matrix or a clean dependency installation. Before the parser change, malformed-input cases failed because the hook was absent. No live MAX send was performed. Parent coordinates published collection counts and changelog after integrating independent fixes.
