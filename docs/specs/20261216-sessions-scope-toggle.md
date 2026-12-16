# Micro-Spec: In-Place Scope Toggle in `/sessions` Picker (SSP-001–003)

[Russian version](20261216-sessions-scope-toggle_RU.md)

Status: **Implemented** (2026-12-16).

## Goal

Allow switching between MAX-only sessions and all-platform sessions directly inside the `/sessions` interactive picker via one button tap edited in place, eliminating the need to manually retype `/sessions all` or `/sessions max`.

## Contracts

- **SSP-001 — Scope toggle button:** In `SessionsMixin._session_picker_card` (`mixins/sessions.py`), when `search` is `None`, add a scope toggle button next to `🔄 Обновить` in the action row:
  - When `include_all=False` (MAX only): button label `🌐 Все` with payload `session:{interaction_id}:scope`.
  - When `include_all=True` (all platforms): button label `🟣 MAX` with payload `session:{interaction_id}:scope`.
  - During search mode (`search` is set), omit the scope toggle button so search stays cross-platform as designed.
- **SSP-002 — In-place refresh with inverted scope:** In `_handle_session_callback`, `action == "scope"` consumes the owner/message-bound interaction, flips `new_include_all = not bool(record.get("include_all"))`, queries fresh rows with `limit=record.get("limit", self._sessions_limit)`, and updates the existing picker message in place via `_post_session_picker(..., include_all=new_include_all, edit_message_id=message_id)` (`PCK-004`). If the toggled scope has zero rows, show a short notice without breaking owner checks; if both edit and fallback post fail, restore the previous interaction record.
- **SSP-003 — Security & regression coverage:** Foreign users, stale `message_id`, or malformed `session:<id>:scope:extra` payloads are rejected fail-closed. Covered by unit tests in `tests/test_session_list_policy.py`.

## Verification

- Unit tests in `tests/test_session_list_policy.py`:
  - `🌐 Все` shown when `include_all=False`, `🟣 MAX` shown when `include_all=True`, hidden when `search` is active.
  - Pressing `scope` toggles `include_all`, preserves `limit`, edits message in place via `_edit_interactive`, and registers a new `interaction_id` bound to the same `message_id`.
  - Store error or double-failure rollback preserves safe behavior; malformed/foreign callbacks rejected.
