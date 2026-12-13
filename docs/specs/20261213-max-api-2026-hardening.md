# Micro-Spec: MAX API 2026 Hardening — Soft Errors, Forwarded Messages, Filename Truncation & Link Previews (A26-001–004)

[Russian version](20261213-max-api-2026-hardening_RU.md)

Status: **Implemented** (2026-12-13).

## Goal

Align the MAX transport with MAX Bot API 2026 edge cases: treat `HTTP 200` JSON responses with `success: false` as errors, expand forwarded messages into agent context, truncate multipart/inbound filenames to 200 characters preserving extensions, and support optional `MAX_DISABLE_LINK_PREVIEW`.

## Requirements

- **A26-001 — `HTTP 200` + `success: false` error detection:** `check_max_json_response(data)` in `mixins/base.py` raises `MaxApiResponseError(code, message)` whenever a JSON dict payload has `success is False`. Applied across outbound sends (`send`, `send_image`, `send_multiple_images`, `_post_interactive`, `_edit_interactive`, `delete_message`, `send_ready_attachment`) and `_poll_loop`.
- **A26-002 — Forwarded message expansion:** When an inbound `message_created` payload contains `message.link` with `type` matching `forward` (case-insensitive), the adapter extracts the forwarded sender name (when present) and forwarded body text, prepending `[Forwarded from <author>]:\n<text>` (or `[Forwarded]:\n<text>`) to the user turn text.
- **A26-003 — 200-char filename truncation with extension preservation:** `truncate_filename(name, max_len=200)` trims overly long filenames while keeping the extension intact. Used in multipart uploads (`mixins/upload_stream.py`) and inbound document caching (`adapter.py`).
- **A26-004 — `MAX_DISABLE_LINK_PREVIEW` (default `false`):** Configurable via `MAX_DISABLE_LINK_PREVIEW` env / `platforms.max.disable_link_preview` YAML / `plugin.yaml` `config_schema`. When enabled, appends `disable_link_preview=true` as a query parameter on `POST /messages`.

## Verification

- `tests/test_api_2026_hardening.py` covers all 4 contracts (`A26-001`–`A26-004`).
