# Per-Chat Session Status Panel — Micro-Spec

[Russian version](20261213-status-panel_RU.md)

Source: User request (2026-12-13) for a per-chat pinned status card with periodic refresh, quick action buttons, DM + group support, separate picker messages, and config toggle.
Base: plugin `bc55e8a`; Core `70bb6d832a` (tested against local Hermes Core checkout; public `SessionDB` / `sessions.json` / `config.yaml` + slash command dispatch).
Goal / in scope: Provide a per-chat status panel message (`inline_keyboard`, enabled by default with opt-out via `false`) in both group chats and DM chats that displays live session, model, model-parameter (reasoning), approval/YOLO, and context usage info, refreshes periodically and on activity, and offers quick action buttons (`Refresh`, `Model`, `Reasoning`, `Approval`, `Sessions`) whose selectors open as separate temporary messages.
Exclusions / invariants:
- Enabled by default (`status_panel` defaults to `true`), with explicit opt-out via `status_panel: false` / `MAX_STATUS_PANEL=false` (or per-chat `/panel off`).
- No Core patching; all mutations to model, reasoning, approvals, YOLO, and session routing go through normal Hermes Core slash commands or existing plugin mixins (`ModelPickerMixin`, `SessionsMixin`).
- Callback payloads are untrusted: every `panel:*` callback must verify `scoped_chat`, `message_id`, and caller authorization (including `admin`/owner gates for approval/sessions).
- MAX Bot API `PUT /chats/{chatId}/pin` only works in group chats/channels where the bot is admin; in DM (`user:<id>`) or on `403`, pinning degrades gracefully without breaking the panel.
- Relative package imports and plugin loader compatibility are preserved.
Assumptions / dependencies:
- MAX API `PUT /chats/{chatId}/pin` accepts `{"message_id": "...", "notify": false}` (confirmed against `dev.max.ru` docs; live MAX verification pending).
- `PUT /messages?message_id=...` edits inline-keyboard messages in place (already used by `_edit_interactive` in `mixins/buttons.py`).

## Behavioral Contract

| ID | Event / Context | Required Result | Acceptance / Code Points | Implementation | Verification |
|---|---|---|---|---|---|
| SP-001 | Config schema & env parsing (`status_panel`, `status_panel_interval`, `status_panel_dm_mode`, `status_panel_auto_create`) | All 4 settings are declared in `plugin.yaml` (`config_schema` + `optional_env`), mapped in `_apply_yaml_config`, read in `MaxAdapter.__init__`, and documented in `docs/setup.md` + `docs/setup_RU.md`. Default `status_panel=true` (opt-out via `false`), `interval=60`, `dm_mode="anchor"`, `auto_create=true`. Invalid values fall back safely. | `tests/test_status_panel.py`; `scripts/check-config-reference.py` | Implemented | Verified (local) |
| SP-002 | Per-chat panel creation, pinning & persistence | Each `scoped_chat` (`chat:<id>` or `user:<id>`) maintains its own panel state (`message_id`, `pinned`, `enabled`, `last_hash`) persisted atomically to `<HERMES_HOME>/state/max_status_panels.json`. Group chats call `PUT /chats/{chatId}/pin` (`notify: false`); `403`/failure degrades gracefully without raising. Group cards are never auto-created on chat activity (they carry no per-member session facts): an explicit `/panel on` or `/panel repin` posts one, and an already-enabled group entry keeps refreshing. DM chats work in `anchor` (edit in place) or `repost` (re-drop after threshold) or `off` mode. Restarting the adapter reuses the persisted `message_id`. | `mixins/status_panel.py`; `tests/test_status_panel.py` | Implemented | Verified (unit); live MAX pin confirmed 2026-12-19 |
| SP-003 | Panel content & deduplicated refresh | Panel displays session ID/title, status (`idle`/`running`), model + provider, reasoning effort + display flag, approval mode + session YOLO flag, context usage (`used/total`, `%`, progress bar), and update time. Group cards are labelled `Чат · группа` and omit the session and context rows instead of rendering placeholder zeros (`new`, `0 / 1.0M`). Periodic background task refreshes active chats every `status_panel_interval` seconds (when > 0); outbound replies / commands schedule debounced refresh. Identical content hash skips `PUT /messages` unless `force=True`. `404`/stale edit failure recreates (and re-pins in groups) the panel. | `mixins/status_panel.py`; `tests/test_status_panel.py` | Implemented | Partial (live MAX edit pending) |
| SP-004 | Panel buttons & separate picker dispatch | Panel keyboard exposes 5 buttons: `Refresh`, `Model`, `Reasoning`, `Approval`, `Sessions`. Clicking `Refresh` forces in-place update (with cooldown). Clicking `Model`, `Reasoning`, or `Sessions` triggers the corresponding separate picker message (never overwriting the pinned panel). Clicking `Approval` opens a separate temporary approval/YOLO picker whose buttons dispatch `/approvals <mode>` or `/yolo` and clean up the temporary picker. | `mixins/status_panel.py`, `adapter.py`; `tests/test_status_panel.py` | Implemented | Verified (unit) |
| SP-005 | Callback security & `/panel` command | Foreign `message_id` or unauthorized user/group callbacks on `panel:*` and `panel_appr:*` are rejected fail-closed without mutating state. `/panel [on\|off\|refresh\|repin]` manages the current chat's panel and is registered in `_set_bot_commands`. Every successful `/panel on\|refresh\|repin` answers with a visible confirmation message (MAX message edits emit no notification, so silence reads as a no-op); the group confirmation states whether the card was actually pinned. | `mixins/status_panel.py`, `adapter.py`; `tests/test_status_panel.py` | Implemented | Verified (unit) |

## Evidence & Handoff

- **2026-12-13** (uncommitted diff on plugin `bc55e8a`, Core `70bb6d832a`):
  - Changed files: `mixins/status_panel.py`, `adapter.py`, `plugin.yaml`, `docs/setup.md`, `docs/setup_RU.md`, `tests/test_status_panel.py`.
  - Unit tests: `pytest tests/test_status_panel.py tests/test_model_picker.py tests/test_lifecycle.py tests/test_olympus_compat.py` — **59 passed** (including 13 new tests in `test_status_panel.py` covering `SP-001`..`SP-005`).
  - Plugin loader import check from outside repo CWD (`importlib.util.spec_from_file_location`): **passed** (`PLUGIN_LOADER_OK`).
  - Doc checks: `scripts/check-config-reference.py` (**passed**, 43/43 env vars + YAML keys), `scripts/check-ru-en-parity.py` (**passed**, 0 problems), `scripts/check_docs_links.py` (**passed**, 0 broken links), `git diff --check` (**passed**).
  - Remaining acceptance: live MAX verification of `PUT /chats/{chatId}/pin` in a group chat, `PUT /messages` editing on old messages, and button callbacks in both group and DM chats.
- **2026-12-13 (default-enabled update)**:
  - Changed `status_panel` / `MAX_STATUS_PANEL` default from `false` to `true` (opt-out via `false`) in `adapter.py`, `mixins/status_panel.py`, `plugin.yaml`, `docs/setup.md`, `docs/setup_RU.md`, and `tests/test_status_panel.py` (added `test_opt_out_via_env_and_extra`).
  - Verification: `pytest tests/test_status_panel.py tests/test_adapter.py tests/test_model_picker.py tests/test_lifecycle.py tests/test_olympus_compat.py tests/test_voice_after_text.py tests/test_send_transport_recovery.py` — **119 passed**.
  - Doc & diff checks: `scripts/check-config-reference.py` (**passed**, 48/48 env vars), `scripts/check-ru-en-parity.py` (**passed**, 0 problems), `scripts/check_docs_links.py` (**passed**, 0 broken links), `git diff --check` (**passed**).
- **2026-12-16 (Core integration polish)**:
  - Added `send_choice_picker` + `_handle_choice_callback` (`choice:*`) in `mixins/status_panel.py` and `adapter.py` so `/reasoning` (and `/fast`) renders interactive buttons instead of text fallback.
  - Added per-chat `_panel_reasoning_overrides` tracking (for `/reasoning`, `choice:*`, `/new`, `/reset`, and session switches) and `display.platforms.max.show_reasoning` precedence in `_collect_status_panel_snapshot`.
  - Updated `_read_session_entry_dict` to query `SessionDB.load_gateway_routing_entries()` (`state.db`) first before falling back to `sessions.json`.
  - Wired instant forced panel refresh into `_on_model_picked` (`mixins/models.py`) and `_handle_session_callback` (`mixins/sessions.py`).
  - Verification: `pytest tests/test_status_panel.py` (**22 passed**), plugin-loader import check (`PLUGIN_LOADER_OK`), and doc/diff checks (**passed**).
- **2026-12-19 (group panel UX + `/panel` feedback)**:
  - Live MAX group evidence: the `/panel` message reached the webhook (`POST /max/webhook 200`) and the handler edited the pinned card `mid.ffffb4df0bcb525801a28f5dc220204f` (`state/max_status_panels.json` `last_updated_at` 20:34:20 MSK), so group pin + edit both work live. The command still looked dead because MAX emits no notification for message edits and the shared group card rendered placeholder rows (`Сессия · new`, `Контекст 0 / 1.0M · 0 сообщ.`).
  - Added a visible confirmation reply to explicit `/panel on|refresh|repin` (reporting whether a group card was actually pinned); group cards are no longer auto-created on chat activity (only explicit `/panel on|repin` posts one, enabled entries keep refreshing); group cards render as `Чат · группа` and drop the session/context rows.
  - Changed files: `mixins/status_panel.py`, `tests/test_status_panel.py`, `docs/specs/20261213-status-panel.md`, `docs/specs/20261213-status-panel_RU.md`, `docs/setup.md`, `docs/setup_RU.md`.
  - Unit tests: `pytest tests/test_status_panel.py tests/test_adapter.py tests/test_group_access.py tests/test_model_picker.py tests/test_lifecycle.py tests/test_audit_remediation.py` — **190 passed** (`test_status_panel.py`: **26 passed**, new `test_group_panel_is_not_auto_created_and_on_command_replies`).
  - Doc & diff checks: see commit evidence (`scripts/check-config-reference.py`, `scripts/check-ru-en-parity.py`, `scripts/check-docs-links.py`, `git diff --check`).
