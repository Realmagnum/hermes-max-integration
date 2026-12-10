# Outstanding work

[Russian version](BACKLOG_RU.md)

Reviewed 2026-11-04 against `db75285b176be9db28d6905d9e40ed2d786f9f1f`; CI and upstream PR state checked on GitHub. Completed work is removed from this list; audit IDs and evidence remain in the [Micro-Spec](docs/specs/20261013-catalog-review-137501.md) and [changelog](CHANGELOG.md). The original audit of `b004c573318f1d5e521255531d1943cc8a8b8b90` remains in Git history. Old checkboxes do not establish current defects.

## Acceptance still outstanding

- [ ] **Media recipient follow-up (outside MR-001–004):** URL-image, location and button methods still have their older explicit-prefix-only routing. Audit those entry points separately with production-path tests before extending bare-negative inference; this local-media fix does not claim coverage there. See [media recipient scope](docs/specs/20261119-media-recipient-routing.md).

Execution resumed on 2026-10-13. Completed items (CODE-06, BUILD-02, DOC-10, CAT-01, INT-01) were verified and moved to [changelog](CHANGELOG.md) and [Micro-Specs](docs/specs/). Remaining acceptance after v2.11.0 publication:

- [ ] **BUILD-01 / DOC-08 · P1 — Final directory-plugin admission and remote-source install.** Minimum-Core clean install and wheel build pass; earlier source admission succeeded. **Acceptance:** validate the final immutable candidate with `hermes plugins validate <plugin-path> --install-deps`; reject both dependency-failure fallback messages; confirm directory assets/runtime import and record remote repository/SHA. A Python wheel is not the complete Hermes directory bundle. The GitHub and Gitea main refs matched at `db75285` on 2026-11-04; remote-source installation remains unverified. The admission-marker change also lacks published-release installation and platform-specific Windows/macOS/Android checks; the wheel evidence predates that change ([DEP limits](docs/specs/20261030-install-admission-markers.md)). [CI](https://github.com/Realmagnum/hermes-max-integration/actions/runs/41252281047) passed admission for this exact source checkout in three pinned Core fixtures, not a remote-source install.
- [ ] **BUILD-03 / MS-009 / MS-010 · P1 — Final CI and dependency audit.** On `db75285`, [GitHub CI](https://github.com/Realmagnum/hermes-max-integration/actions/runs/41252281047) passed tests, admission, security and the plugin-only dependency audit (`[test,stt,tables]`). The audit excludes Core; the historical pinned Core PyJWT 2.13.0 audit reported 14 advisories, and its current status is not established. **Acceptance:** record exact candidate CI and base/test/table/STT audit results; resolve the upstream constraint compatibly. Do not equate the plugin-only audit with a Core-inclusive audit or use incompatible overrides. The successful run used GitHub Actions; the old Gitea-runner criterion remains unverified.
- [ ] **CAT-02 / MS-011 · P1 — Complete live delivery and approvals.** Live text, file delivery, model picker and clarify prompts are confirmed in MAX; standalone text+file has API readback. **Acceptance:** verify live execution approval prompt selection (`_send_exec_approval_prompt`) with real offered choices in the running gateway. Commit no real credentials/recipients.

## Planned subproject: MAX deployment test stand

- [ ] **MTS-001–008 — Isolated simulator and periodic clean-install smoke.** Build a small local MAX API simulator, install current upstream Hermes Core and this plugin through the supported CLI in a disposable environment, run polling/webhook and key behavior checks, and publish revision-pinned redacted results. Protocol changes in real MAX are addressed only when observed. Contract: [Micro-Spec](docs/specs/20261020-max-deployment-test-stand.md); execution: [.hermes plan](.hermes/plans/2026-10-20_172722-max-deployment-test-stand.md). Not implemented or scheduled; isolated runner not yet selected.

- [ ] **SRT-001–005 · P2 — Full last-two-messages replay on `/sessions` switch.** Add `MAX_SESSIONS_RESUME_FULL_TAIL` (`platforms.max.sessions_resume_full_tail`, default `true`) to replay the last 2 non-empty `user`/`assistant` messages in full as separate messages (chunked `<= 3600` chars, `voice_after_text=False`) right after the short confirmation card. Details: [Micro-Spec](docs/specs/20261210-sessions-resume-full-tail.md).
- [ ] **OLY-FOLLOWUP · P2 — Hermes v1.0.0 (Olympus) post-adoption follow-ups.** After landing [OLY-001–004](docs/specs/20261210-hermes-v1-olympus-compat.md): (1) visually verify `desktop/plugin.js` in the redesigned Desktop v1.0.0 workspace and Webapp; (2) evaluate `ctx.post_card` for non-turn status/diagnostics cards; (3) migrate remaining `[PRIVATE]` imports flagged by `hermes_cli/data/plugin_api.json` (`ctx.redact_text`, `StandaloneSendPolicy`, `hermes_cli.setup` helpers) where public replacements exist without breaking Core 0.21.4; (4) update pinned SHA in `NousResearch/hermes-agent` `plugin-catalog/max-platform.yaml`.
- [ ] **TBL-FOLLOWUP · P2 — Extended renderer acceptance.** The table/list feature is complete and the user confirmed the combined image and copy in MAX. Remaining independent checks: long-text/file delivery in MAX, mobile zoom, resource measurements, clean installation with current Core, supported-platform coverage and full Pillow fallback acceptance. Keep Chromium sandbox enabled. Local Core contained a separate uncommitted fix; it does not prove a clean installation. MAX streaming must be disabled. SVG was stopped by user decision. Details: [Micro-Spec](docs/specs/20261104-table-renderer-evaluation.md).

## Additional planned work

- [ ] **OPS-001–010 · P1 — MAX bot operations.** The [proposed contract](docs/specs/20261031-bot-ops-tools.md) is present, but `ops/`, registration and its tests are absent at `db75285`. Resolve the caller identity and per-chat authorization contract with Core before exposing read or write tools; a token/allowlist alone must not be assumed to establish the caller. Then implement and test the scoped operations; live mutations need an explicitly approved throwaway chat.
- [ ] **CI-CORE-01 · P1 — Refresh the Core compatibility fixture.** The `current` fixture is still `ca13a78`, before Core commit `65a82c53f94` that pins Playwright 1.64. [DEP evidence](docs/specs/20261030-install-admission-markers.md) explains why the old collision passed CI. Select and pin a newer Core revision, resolve compatibility failures without weakening gates, and record tests and admission with exact SHAs. A moving upstream watch is a separate decision.
- [ ] **GRP-LIVE-01 · P2 — Group access live acceptance.** Automated policy and callback checks passed; [GRP evidence](docs/specs/20261022-group-access.md) records no live group messages or callbacks. On an approved test bot/group, verify allowed and denied messages and callbacks without exposing identities or secrets.
- [ ] **PICKER-01 · P2 — Preserve model picker on page transition failure.** The current pagination deletes the existing message before sending the next page (`adapter.py`); a failed send can leave no usable picker. Define and test failure recovery, including deletion and send failures and stale callbacks, without weakening owner checks.

## Recently closed in this cycle (verified evidence recorded)

- **TBL table/list delivery:** Compact tables and cards, layout selection, captions and copyable card text implemented; the user confirmed the combined card image and text in MAX. Extended acceptance remains under TBL-FOLLOWUP. [Specification](docs/specs/20261104-table-renderer-evaluation.md).

- **CAT-03 / MS-012:** [PR #137501](https://github.com/NousResearch/hermes-agent/pull/137501) was approved and merged on 2026-10-16; catalog review decision is complete.
- **INT-01 / Q-001–006:** Native `clarify` choices with Core gateway resolution, single button per row layout, Other text interception, duplicate MessageEvent elimination, and live user verification in chat.
- **CODE-06 / REL-001:** Model picker requester binding and fail-closed handling for unowned group sessions (`tests/test_model_picker.py`).
- **BUILD-02 / REL-003:** Pinned supported Python matrix to `>=3.12` (Python 3.11 excluded); Core >=0.21.4 verified.
- **CAT-01 / MS-006:** Desktop UI visual acceptance completed (EN default, RU pack, date localization); recorded static manifest description limitation.
- **DOC-10 / REL-005:** External claims verification register refreshed on 2026-10-13 (`docs/external-claims.md`).

Historical CI evidence for documentation baseline `887611a`: [GitHub Actions run 38408393501](https://github.com/Realmagnum/hermes-max-integration/actions/runs/38408393501) passed minimum Python 3.12, baseline/current Python 3.14 and security jobs; dependency audit failed with 14 PyJWT 2.13.0 advisories. BUILD-03 remains open. Python 3.11 investigation was later superseded by the verified Python >=3.12 support policy; BUILD-02 is closed.

Release publication completed on 2026-10-14: [v2.11.0](https://github.com/Realmagnum/hermes-max-integration/releases/tag/v2.11.0), tag commit `50c7a9a7c16b6207a079b7b883718dd863e9e951`, English notes, complete directory ZIP, wheel and SHA256SUMS. [Exact candidate CI](https://github.com/Realmagnum/hermes-max-integration/actions/runs/38473952610) passed minimum/baseline/current tests and directory admission plus security; dependency audit failed with 14 upstream PyJWT advisories. Publication does not close BUILD-03, remote-source installation or live execution-approval acceptance.

## Closing a task

Close only independently verified acceptance. Update MS status/evidence and EN/RU changelog; remove completed items here. Retain residual conditions explicitly instead of keeping fixed defects in the roadmap. A failing audit or an unperformed live check stays open.
