# Micro-Spec: Quick Recent Models in `/model` Picker (RMD-001–004)

[Russian version](20261216-recent-models-picker_RU.md)

Status: **Implemented** (2026-12-16).

## Goal

Reduce `/model` switching from 3–4 taps (provider → page → model) to 1 tap by showing the user's recently selected models at the top of the initial `/model` picker screen (inspired by `opencode-telegram-bot`).

## Contracts

- **RMD-001 — Persistent recent-models store:** `ModelPickerMixin` (`mixins/models.py`) persists up to `4` most recently picked `(provider_slug, model_id)` pairs in `<HERMES_HOME>/max_recent_models.json` (same directory parent as `AUDIO_CACHE_DIR`, mode `0o600` on POSIX). Most recent pick is placed first; duplicates are deduplicated and moved to the front. No tokens, secrets, or user PII are stored.
- **RMD-002 — Top quick-pick block on `/model`:** `send_model_picker` and `_on_model_back` filter saved recent entries against the currently available `providers` list (both `provider_slug` and `model_id` must still exist). Matching entries render at the top of the inline keyboard (1 button per row, prefixed with `⭐ ` or `✅ ` if currently active) with payload `model:pick:{model_id}:{provider_slug}`, followed by the existing 2-column provider buttons and `🔴 Cancel`.
- **RMD-003 — One-tap selection & owner safety:** Tapping a recent-model button flows through the existing `_handle_model_callback` → `_on_model_picked` path, preserving all `CODE-06` owner, `message_id`, and TTL checks. Successful selection updates the recent list.
- **RMD-004 — Fail-safe I/O:** Corrupt JSON, unreadable/unwritable filesystem, or missing directory never breaks `/model`; the picker silently degrades to the provider-only list and logs at `DEBUG`.

## Verification

- Unit tests in `tests/test_model_picker.py`:
  - Recent models recorded on pick, deduplicated, capped at 4, and rendered at the top of `send_model_picker` and `_on_model_back`.
  - Stale models/providers no longer present in `providers` are filtered out.
  - One-tap pick from the first screen invokes `on_model_selected` and respects owner/message-id isolation.
  - Corrupt or unwritable recent-models file degrades gracefully without raising.
