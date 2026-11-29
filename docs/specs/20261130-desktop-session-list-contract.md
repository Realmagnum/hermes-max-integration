# Desktop `session.list` contract — Micro-Spec

Source: [issue #7](https://github.com/Realmagnum/hermes-max-integration/issues/7), [NousResearch/hermes-agent#159706](https://github.com/NousResearch/hermes-agent/issues/159706)
Baseline: plugin `0a1ce954df90ccb78d72a6da82e708000a9d0690`; Core session authority and legacy `session.list` contracts read at v0.23.0 (`gateway/session_controls.py:567`, `tui_gateway/methods_session.py:536`) and rechecked on 0.23.3
Intent / in scope: make the MAX Sessions page load on the Desktop local ("This device") connection and show completed as well as active MAX conversations, without breaking the legacy handler used by remote/ssh dashboards.
Non-goals / invariants: no Core patch; no page-level pagination beyond the first bounded page; MAX filtering, locale behavior, search, session opening and statusbar contributions stay unchanged.
Assumptions / dependencies: authority accepts `limit` 1..200 and `scope` `live|stored`; the legacy handler accepts any `limit` and rejects unknown keys such as `scope` with `invalid_params`. Upstream #159706 may later unify both handlers; the fallback remains correct until then.

| ID | Trigger / context | Required result | Acceptance / code anchors | Implementation | Verification |
|---|---|---|---|---|---|
| DSC-001 | The page fetches sessions through `host.request` | Every request uses `limit: 199`; no request exceeds the authority's 200 bound | Request params asserted in `tests/desktop_locale_harness.cjs::sessionListContracts` | Implemented | Verified 2026-11-30 |
| DSC-002 | The authority handler serves the page | Both `scope: 'stored'` and `scope: 'live'` are read, rows merge by `id`, completed and active MAX rows render, and non-MAX rows stay hidden | Harness authority case: closed and live MAX rows visible, telegram row absent | Implemented | Verified 2026-11-30 |
| DSC-003 | The legacy handler refuses the authority-only `scope` key | The page retries once with `{limit: 199}` and renders the returned MAX rows instead of showing an error | Harness legacy case asserts the two-call sequence and the rendered row | Implemented | Verified 2026-11-30 |
| DSC-004 | A non-parameter failure occurs (transport, gateway outage) | The error stays visible in the page; the fallback does not swallow it | Harness broken case asserts `Could not load sessions: network down` | Implemented | Verified 2026-11-30 |
| DSC-005 | The shipped Desktop entry and release metadata are checked | The Node harness executes `desktop/plugin.js` itself; version 2.12.1 mirrors in `plugin.yaml`/`pyproject.toml`/changelogs; the dated external claim names the two handlers | `node tests/desktop_locale_harness.cjs`; `pytest tests/test_desktop_locale_behavior.py`; `python scripts/check-doc-claims.py` | Implemented | Verified 2026-11-30 |

## Evidence and handoff

- Baseline failure: `desktop/plugin.js` sent `{ limit: 300 }`; the authority handler rejects anything above 200 with a bare `invalid_params`, and the default `scope` is `live`, so completed sessions were absent even after clamping.
- Candidate checks: `node tests/desktop_locale_harness.cjs` passes the existing locale/view cases plus the authority, legacy-fallback and transport-error cases; the full Python suite is 919 passed.
- Core source read-only check: v0.23.0 authority lines 567–574 and legacy lines 536–543; 0.23.3 authority adds `workspace`/`picker` but keeps the 1..200 bound and the `scope` defaults.
- Upstream support recorded in #159706: plugin-facing unification (clamp rather than refuse, name the field, document `scope`). The plugin-side fallback does not depend on that change.
- Not run: a live Desktop window and MAX delivery. The Node harness executes the shipped entry with a fake host; visual acceptance stays pending with the reporter.
