# Micro-Spec: In-Place Picker Editing & Safe Fallback (PCK-001–004)

[Russian version](20261210-picker-edit-pagination_RU.md)

Status: **Implemented** (2026-12-10). Closes `PICKER-01`.

## Goal

Eliminate chat flicker and picker loss during `/model` pagination, provider/back transitions, and `/sessions` refresh by editing the existing interactive message in place (`PUT /messages` with updated `inline_keyboard`), falling back to send-before-delete so a failed send never destroys the active picker.

## Requirements

- **PCK-001 — `_edit_interactive` transport helper:** `ButtonsMixin` exposes `_edit_interactive(chat_id, message_id, text, buttons)` sending `PUT {MAX_API_BASE}/messages?message_id=<id>` with `format: "markdown"` and `attachments: [{"type": "inline_keyboard", "payload": {"buttons": buttons}}]`. Failures call `_note_transport_failure`, log, and return `SendResult(success=False)` without raising.
- **PCK-002 — Model picker in-place transitions:** `_on_model_provider_selected` (both initial provider→models and page navigation) and `_on_model_back` try `_edit_interactive` on the current active message first. On success, the message ID stays unchanged and no `delete_message` or artificial `sleep(0.3)` is executed.
- **PCK-003 — Send-before-delete fallback & state rollback:** When `_edit_interactive` fails (or no message ID exists), the adapter calls `_post_interactive` first. Only if `_post_interactive` succeeds does it update the stored message ID and best-effort delete the superseded message. If both edit and send fail, the previous message is NOT deleted and `state` (`selected_provider`, `model_page`, `model_total_pages`, message IDs) is preserved so the existing picker remains usable and owner-bound.
- **PCK-004 — `/sessions` refresh in-place update:** Pressing `refresh` in `/sessions` attempts `_edit_interactive` on the existing picker message with a freshly registered `interaction_id` bound to the same `message_id`, owner, `include_all`, `search`, and `limit`. On edit failure, it falls back to send-before-delete so the picker is never lost.

## Verification

- Unit tests in `tests/test_model_picker.py` and `tests/test_session_list_policy.py` covering:
  - In-place `PUT /messages` with inline keyboard for model pagination, provider select, back, and session refresh.
  - Fallback to `_post_interactive` followed by `delete_message` when `_edit_interactive` fails.
  - Preservation of existing message and state rollback when both `_edit_interactive` and `_post_interactive` fail (stale callback and owner checks preserved).
