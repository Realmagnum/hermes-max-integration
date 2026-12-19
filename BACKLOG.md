# Outstanding work

[Russian version](BACKLOG_RU.md)

Reviewed 2026-12-16 against `937a0e4`; release `v2.12.0` published (`951eca7`, PR [#168171](https://github.com/NousResearch/hermes-agent/pull/168171) opened for Hermes catalog); next-cycle specs (`A26-001–004`, `SQH-001–003`, `RLIM-001–003`, `MTC-001–003`, `RPLY-001–003`, `SP-001–005`) implemented and moved to [CHANGELOG.md](CHANGELOG.md) and [docs/specs/](docs/specs/).

## Pre-release checklist for v2.12.0

- [ ] **BUILD-01 / DOC-08 · P1 — Remote-source install & release bundle validation.** Validate the immutable release candidate with `hermes plugins validate <plugin-path> --install-deps` and verify remote-source installation via `hermes plugins install` on Linux/Windows/macOS. Record exact commit SHA and release artifacts (directory ZIP, wheel, `SHA256SUMS`). Local audit remediation `AUD-003` rebuilt the wheel with the complete package/resources and verified isolated import plus the real Hermes entry-point loader; remote-source, Windows/macOS and release-bundle checks remain open.
- [ ] **BUILD-03 / MS-009 · P1 — Exact candidate green CI.** Record the final green GitHub Actions CI run for the `v2.12.0` release tag (`test-minimum-core`, `test`, `test-current-core`, `security`, `dependency-audit`, and portability jobs).
- [ ] **CAT-02 / GRP-LIVE-01 · P1 — Live QA on test bot (`srv-test`).** Verify in a live MAX chat without committing secrets or real IDs: (1) execution approval prompt selection (`_send_exec_approval_prompt`) with real choices; (2) allowed and denied group messages and callbacks ([GRP evidence](docs/specs/20261022-group-access.md)).
- [ ] **OLY-CATALOG · P1 — Refresh catalog pin.** After tagging `v2.12.0`, update the pinned commit SHA in `NousResearch/hermes-agent` `plugin-catalog/max-platform.yaml`.

## Planned improvements (P2)

- [ ] **OLY-FOLLOWUP · P2 — Hermes v1.0.0 (Olympus) visual Webapp check.** Remaining item after [OLY-001–006](docs/specs/20261210-hermes-v1-olympus-compat.md) (Desktop v1.0.0 checked and refined in `135ff0e`; `ctx.post_card` and `[PRIVATE]` imports audited 2026-12-11): verify `desktop/plugin.js` in Hermes Webapp if used.
- [ ] **TBL-FOLLOWUP · P2 — Extended renderer acceptance.** Remaining independent checks for [TBL](docs/specs/20261104-table-renderer-evaluation.md): long-text/file delivery in MAX, mobile zoom readability, resource measurements, and clean-install verification with current Core. Keep Chromium sandbox enabled and MAX streaming disabled.
- [ ] **OPS-001–010 · P3 (Deferred / Out of core scope) — MAX bot operations.** Contract exists ([20261031-bot-ops-tools.md](docs/specs/20261031-bot-ops-tools.md)). Interesting capability (reading history, listing chats/members, pinning/admin), but it falls outside the core goal of this plugin (MAX transport gateway) and remains blocked on a Core caller-identity and per-chat authorization contract; not planned for the near term.
- [ ] **PR #5 decision · P2 — MAX-provided voice transcription priority.** Decide whether to merge, adapt, or close open GitHub PR #5 (`feat: prefer MAX-provided transcription for voice/audio attachments`).
- [ ] **AUD-LIVE · P2 — Post-audit live MAX acceptance.** On an approved test bot, confirm group admin/panel behavior (`MAX_GROUP_ADMIN_USERS`), approval acknowledgement via `POST /answers` in dialog and group, webhook telemetry authorization through the reverse proxy, and a real WAV/FLAC upload. Local automated evidence and remaining cross-OS/CI gates are recorded in [audit remediation](docs/specs/20261215-audit-remediation.md).
- [ ] **SP-LIVE · P2 — Live MAX status panel acceptance.** Verify on an approved test bot: live `PUT /chats/{chatId}/pin` in a group chat, `PUT /messages` editing on older panel messages, and live `panel:*` / `choice:*` button callbacks in both DM and group chats ([status panel spec](docs/specs/20261213-status-panel.md)). Partially confirmed live on 2026-12-19 (production bot, group `-82604908129704` + owner DM): group pin + in-place `PUT /messages` edit of the card and DM `panel:refresh|model|reasoning|sessions|approval` callbacks. Still pending: `panel:*` button callbacks inside a group chat and `choice:*` picks.

## Future / larger subprojects (P3)

- [ ] **MTS-001 / MTS-008 · P3 — Run test stand clean-install on isolated Linux host & configure schedule.** The loopback-only simulator, transport boundary, smoke runner, fake LLM, and `test-stand/run_clean_install.sh` are implemented and verified in `adapter` mode (`tests/test_max_simulator.py`, `tests/test_test_stand_routing.py`, `tests/test_stand_smoke.py`). Remaining: run `run_clean_install.sh` once on a disposable Linux VM/LXC against current upstream Core and enable a scheduled workflow/cron once a runner is provisioned. Contract: [Micro-Spec](docs/specs/20261020-max-deployment-test-stand.md).

## Closing a task

Close only independently verified work. Update the spec status/evidence and EN/RU changelog, then remove completed items from this file.
