# Micro-Spec: Interactive `/maxsettings` Runtime Panel (MST-001–005)

[Russian version](20261216-max-settings-panel_RU.md)

Status: **Implemented** (2026-12-16).

## Goal

Provide an owner-only in-chat interactive settings panel (`/maxsettings`) edited in place via `_edit_interactive` (`PUT /messages`), allowing runtime toggling of MAX-specific options without editing `.env` or restarting the gateway (inspired by `opencode-telegram-bot`'s `/settings`).

## Contracts

- **MST-001 — Command registration & authorization:** `/maxsettings` is registered in `_set_bot_commands()` (27/32 MAX limit) and intercepted in `adapter.py`. Only authorized owners (same fail-closed rule as `_cross_session_allowed` / owner allowlist; denied when `MAX_ALLOW_ALL_USERS=true` without explicit owner) can open or mutate the panel; non-owners receive no state changes.
- **MST-002 — Runtime toggles rendered in place:** The panel displays current state and inline toggle buttons (1 per row) with callback prefix `maxcfg:<interaction_id>:<action>`:
  - `table_image` — toggles `self._table_as_image` (`✅` / `❌`);
  - `table_layout` — cycles `self._table_layout` (`auto` → `table` → `cards` → `auto`);
  - `voice_after_text` — toggles `self._voice_after_text` (`✅` / `❌`);
  - `resume_tail` — toggles `self._sessions_resume_full_tail` (`✅` / `❌`);
  - `sessions_all` — toggles `self._sessions_default_all` (`✅` / `❌`);
  - `close` — removes/neutralizes the panel and drops interaction state.
- **MST-003 — In-place update & safe fallback:** Each toggle updates the adapter runtime attribute (never writes secrets or `.env` files), refreshes the card via `_edit_interactive` on the same `message_id` with a fresh TTL, and falls back to send-before-delete if edit fails (`PCK-003`).
- **MST-004 — Owner, message-id, and TTL binding:** Panel state is bound via `_register_interaction("maxcfg", ...)` with owner user ID, `scoped_chat`, `message_id`, and `900s` TTL. Taps from other users, stale messages, or expired panels are ignored fail-closed.
- **MST-005 — Documentation parity:** `/maxsettings` is documented in `README.md`, `README_RU.md`, `docs/api.md`, `docs/api_RU.md`, `docs/features.md`, and `docs/features_RU.md`, and covered by `tests/test_max_settings_panel.py`.

## Verification

- Unit tests in `tests/test_max_settings_panel.py` covering owner authorization (open/closed bot, group vs DM), all 5 toggles + close, in-place `PUT /messages` editing, fallback on edit error, and rejection of foreign/stale/expired callbacks.
