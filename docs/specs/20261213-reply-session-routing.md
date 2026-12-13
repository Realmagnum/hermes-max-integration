# Micro-Spec: Reply-to-Session LRU Index & Quick-Switch Button (RPLY-001–003)

[Russian version](20261213-reply-session-routing_RU.md)

Status: **Implemented** (2026-12-13).

## Goal

Track which Hermes session produced each outbound MAX message (`mid → session_id`) in a bounded persistent LRU index, and when an authorized owner replies to a message from a *different* session, offer an owner-bound one-tap button to switch back to that session without breaking the current turn.

## Requirements

- **RPLY-001 — Persistent LRU index (`mixins/reply_routing.py`):** `ReplySessionIndex(path, max_entries=500)` stores `{mid: {"session_id", "chat_id", "ts"}}` in `<HERMES_HOME>/max_reply_sessions.json` (mode `0600` on POSIX, atomic `os.replace`, bounded to 500 entries). Outbound `send()` records `mid → session_id` when a session ID is known (from `metadata` or `_active_chat_session`).
- **RPLY-002 — Cross-session reply quick-switch hint:** On inbound `message_created` with `message.link.type == "reply"`, if the replied `mid` maps to a `target_sid` different from the chat's active session and the sender passes `_cross_session_allowed(user_id)`, the adapter posts a compact owner-bound button (`rply:<id>:switch`) that triggers `/resume --all <target_sid>` on tap (verified via `_register_interaction` / `_consume_interaction`). Same-session replies or unauthorized users receive no button.
- **RPLY-003 — Regression tests:** `tests/test_reply_session_routing.py` covers LRU persistence, eviction, cross-session reply hint, same-session silence, and owner-bound callback switching.
