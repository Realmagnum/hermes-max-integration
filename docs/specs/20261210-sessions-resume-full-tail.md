# Full Last-Two-Messages Replay on Session Switch (`/sessions`) — Micro-Spec

Source: user request (2026-12-10); extends [interactive session picker](20261016-interactive-sessions.md) and [session list policy](20261021-session-list-policy.md)
Baseline: plugin `35e9a044e0dce5a765ce13e067dd7e68df4c14dd` (`mixins/sessions.py`, `adapter.py`, `plugin.yaml`, `docs/setup.md`)
Intent / in scope: add a dedicated boolean setting (`MAX_SESSIONS_RESUME_FULL_TAIL` / `platforms.max.sessions_resume_full_tail` / `config_schema.sessions_resume_full_tail`, default `true`) that, right after the short session-switch confirmation card from a `/sessions` button pick, sends the last 2 non-empty `user`/`assistant` messages of the resumed session's context in full as separate chat messages with safe chunking below 4000 characters and without voice synthesis.
Non-goals / invariants: no Core patches; no weakening of `_cross_session_allowed` / callback-owner authorization; `tool` and `system` messages are never replayed; auto-TTS (`MAX_VOICE_AFTER_TEXT`) is never triggered for replayed history messages; failure to read history must never block or fail the session switch itself.
Assumptions / dependencies: history is read from the active session store (`include_ancestors=True`, matching existing `_session_context` in `mixins/sessions.py`). Chunking must stay conservatively below MAX's 4000-character limit (target cap **3600 characters** per chunk including role header and `(i/n)` prefix) so formatting overhead never triggers MAX API rejections.

| ID | Trigger / context | Required result | Acceptance / code anchors | Implementation | Verification |
|---|---|---|---|---|---|
| SRT-001 | Operator configures `MAX_SESSIONS_RESUME_FULL_TAIL` (env), `platforms.max.sessions_resume_full_tail` (YAML), or `hermes plugins config max-platform` | Setting defaults to `true`; env overrides YAML; invalid tokens fall back to `true`; documented in `plugin.yaml` (`optional_env` + `config_schema`), `docs/setup.md`, and `docs/setup_RU.md` | `adapter.py`, `plugin.yaml`, `docs/setup.md`, `docs/setup_RU.md`, `scripts/check-config-reference.py` | Planned | Pending |
| SRT-002 | Owner selects a session button in `/sessions` with `sessions_resume_full_tail=true` | After Core confirms `/resume` and the short confirmation card is delivered, the adapter sends the last 2 non-empty `user`/`assistant` messages in chronological order as **separate messages** (skipping `tool`/`system` and blank entries; 1 message if only 1 exists; 0 if empty) | `mixins/sessions.py`, `tests/test_interactive_sessions.py` | Planned | Pending |
| SRT-003 | One or both replayed messages exceed safe single-message length | Each message is prefixed with its role label (e.g. `👤 **Вы:**` / `🤖 **Агент:**`) and split with a conservative chunk budget (**<= 3600 chars** per chunk, leaving >= 400 chars headroom below MAX's 4000-char limit), preserving fenced code blocks and never dropping characters | `mixins/sessions.py`, `adapter.py`, `tests/test_interactive_sessions.py` | Planned | Pending |
| SRT-004 | `MAX_VOICE_AFTER_TEXT=true` is active during session switch | Replayed history messages are sent with `voice_after_text=False`, so auto-TTS never voices historical messages | `mixins/sessions.py`, `tests/test_interactive_sessions.py` | Planned | Pending |
| SRT-005 | Operator sets `MAX_SESSIONS_RESUME_FULL_TAIL=false` or session store raises on read | When `false`, only the existing short confirmation card is sent (no full tail). On store read error, the switch still succeeds and logs a debug/warning without crashing | `mixins/sessions.py`, `tests/test_interactive_sessions.py` | Planned | Pending |

## Design notes

- **Message selection:** Reuse the single `get_messages(session_id, include_ancestors=True)` read in `mixins/sessions.py` (extending `_session_context` or a companion helper `_session_context_with_tail`) to avoid querying the DB twice on every button click. Keep only messages where `role in {"user", "assistant"}` and `isinstance(content, str) and content.strip()`, and take `[-2:]` in chronological order.
- **Delivery order:**
  1. Core confirms `/resume --all <session_id>`.
  2. Post-delivery callback sends the existing short confirmation card (`_session_confirmation`).
  3. If `self._sessions_resume_full_tail` is `True`, send each of the last 2 messages sequentially in chronological order via `await self.send(scoped_chat, chunk, voice_after_text=False)`.
- **Conservative chunking (`<= 3600` chars):** Use `_chunk_text` with an explicit limit of `3600` (well below `MAX_MESSAGE_LENGTH = 4000`) so role headers, `(i/n)\n` numbering, and Markdown fence closures never push a payload over MAX's 4000-character hard limit.
