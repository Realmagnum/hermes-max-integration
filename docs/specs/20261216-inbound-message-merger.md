# Micro-Spec: Optional Inbound Message & Album Merger (MRG-001–005)

[Russian version](20261216-inbound-message-merger_RU.md)

Status: **Implemented** (2026-12-16).

## Goal

Optionally coalesce rapid back-to-back messages or multi-photo bursts from the same sender in the same MAX chat into a single `MessageEvent`, avoiding multiple parallel LLM turns when users forward several messages or send photos + caption separately (inspired by `opencode-telegram-bot`'s `message-merger.ts` and `media-group-handler.ts`).

## Contracts

- **MRG-001 — Configuration (opt-in, default off):**
  - Env var: `MAX_MESSAGE_MERGE_MS` (integer, default `0`, clamped to `0..5000`; `0` disables merging completely for 100% backward compatibility).
  - YAML key: `platforms.max.message_merge_ms`; declared in `plugin.yaml` (`optional_env` + `config_schema`) and Desktop locales (`locales/en.desktop.yaml`, `locales/ru.desktop.yaml`).
- **MRG-002 — Bypass rules (never delayed):** Slash commands (`text.startswith("/")`), messages resolving an active pending clarify prompt, and any message when `message_merge_ms == 0` bypass the merger and enqueue immediately. If a bypass message arrives while a buffer is pending for the same `(scoped_chat, user_id)`, flush the pending buffer first to preserve ordering.
- **MRG-003 — Debounce & bounded coalescing:** Regular inbound `MessageEvent`s keyed by `(scoped_chat, user_id)` reset a debounce timer of `message_merge_ms / 1000.0` seconds. Coalescing merges:
  - non-empty `text` parts joined with `"\n"`;
  - `media_urls` and `media_types` concatenated in arrival order;
  - `message_id` / `raw_message` kept from the first (or latest reply-anchor) event consistently.
  - Hard safety bounds: flush immediately when a batch reaches `5` messages or `4000` combined characters so a burst cannot starve the agent or exceed MAX limits.
- **MRG-004 — Clean teardown:** `disconnect()` cancels pending debounce timers and clears merge buffers without leaking background tasks or raising.
- **MRG-005 — Documentation & tests:** Documented in `docs/setup.md`, `docs/setup_RU.md`, `docs/features.md`, `docs/features_RU.md`, `plugin.yaml`, and `locales/*.desktop.yaml`. Verified by `tests/test_message_merger.py` and all doc-contract scripts (`check-config-reference.py`, `check-ru-en-parity.py`, `check_docs_links.py`, `test_locales_manifest.py`).

## Verification

- Unit tests in `tests/test_message_merger.py`:
  - `MAX_MESSAGE_MERGE_MS=0` (default) enqueues immediately without timer overhead.
  - Rapid text + photo bursts from the same `(chat, user)` coalesce into one `MessageEvent` with combined text and ordered media.
  - Different users in the same group chat are never merged together.
  - Slash commands flush pending buffer first and are never merged with regular text.
  - Hard caps (5 messages / 4000 chars) trigger immediate flush; `disconnect()` cancels pending timers cleanly.
