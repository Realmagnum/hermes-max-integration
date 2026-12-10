# Outstanding work

[Russian version](BACKLOG_RU.md)

Reviewed 2026-12-10 against `c36ea08`; GitHub Actions CI run [#48610762216](https://github.com/Realmagnum/hermes-max-integration/actions/runs/48610762216) passed `test-minimum-core` (Python 3.12), `test` (Python 3.14), `test-current-core` (Hermes v1.0.0 Olympus, Python 3.14), `security`, `dependency-audit`, and Ubuntu/Windows upload portability. Completed items live in [CHANGELOG.md](CHANGELOG.md) and [docs/specs/](docs/specs/).

## Pre-release checklist for v2.12.0

- [ ] **BUILD-01 / DOC-08 · P1 — Remote-source install & release bundle validation.** Validate the immutable `v2.12.0` release candidate with `hermes plugins validate <plugin-path> --install-deps` and verify remote-source installation via `hermes plugins install` on Linux/Windows/macOS. Record exact commit SHA and release artifacts (directory ZIP, wheel, `SHA256SUMS`).
- [ ] **BUILD-03 / MS-009 · P1 — Exact candidate green CI.** Record the final green GitHub Actions CI run for the `v2.12.0` release tag (`test-minimum-core`, `test`, `test-current-core`, `security`, `dependency-audit`, and portability jobs).
- [ ] **CAT-02 / GRP-LIVE-01 · P1 — Live QA on test bot (`srv-test`).** Verify in a live MAX chat without committing secrets or real IDs: (1) execution approval prompt selection (`_send_exec_approval_prompt`) with real choices; (2) allowed and denied group messages and callbacks ([GRP evidence](docs/specs/20261022-group-access.md)).
- [ ] **OLY-CATALOG · P1 — Refresh catalog pin.** After tagging `v2.12.0`, update the pinned commit SHA in `NousResearch/hermes-agent` `plugin-catalog/max-platform.yaml`.

## Planned improvements (P2)

- [ ] **Media recipient follow-up (outside MR-001–004):** URL-image (`send_image`), location, and `send_buttons` still use explicit-prefix-only routing. Audit those entry points with production-path tests before extending bare-negative ID inference. See [media recipient scope](docs/specs/20261119-media-recipient-routing.md).
- [ ] **OLY-FOLLOWUP · P2 — Hermes v1.0.0 (Olympus) post-adoption follow-ups.** Remaining items after [OLY-001–006](docs/specs/20261210-hermes-v1-olympus-compat.md): (1) visually verify `desktop/plugin.js` in the redesigned Desktop v1.0.0 workspace and Webapp; (2) evaluate `ctx.post_card` for non-turn status/diagnostics cards; (3) migrate remaining `[PRIVATE]` imports flagged by `hermes_cli/data/plugin_api.json` (`ctx.redact_text`, `StandaloneSendPolicy`, `hermes_cli.setup` helpers) where public replacements exist without breaking Core 0.21.4.
- [ ] **TBL-FOLLOWUP · P2 — Extended renderer acceptance.** Remaining independent checks for [TBL](docs/specs/20261104-table-renderer-evaluation.md): long-text/file delivery in MAX, mobile zoom readability, resource measurements, and clean-install verification with current Core. Keep Chromium sandbox enabled and MAX streaming disabled.
- [ ] **OPS-001–010 · P2 (Blocked by Core) — MAX bot operations.** Contract exists ([20261031-bot-ops-tools.md](docs/specs/20261031-bot-ops-tools.md)), but implementation is blocked until Core provides a caller identity and per-chat authorization contract; a token/allowlist alone must not be assumed to establish caller identity.
- [ ] **PR #5 decision · P2 — MAX-provided voice transcription priority.** Decide whether to merge, adapt, or close open GitHub PR #5 (`feat: prefer MAX-provided transcription for voice/audio attachments`).

## Future / larger subprojects (P3)

- [ ] **MTS-001–008 · P3 — MAX deployment test stand.** Build an isolated local MAX API simulator and periodic clean-install smoke runner for upstream Core + plugin. Contract: [Micro-Spec](docs/specs/20261020-max-deployment-test-stand.md); plan: [.hermes plan](.hermes/plans/2026-10-20_172722-max-deployment-test-stand.md).

## Closing a task

Close only independently verified work. Update the spec status/evidence and EN/RU changelog, then remove completed items from this file.
