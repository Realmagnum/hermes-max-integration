# Micro-Spec: Extended Read-Only RPC & Desktop Diagnostics (DSP-001–003)

[Russian version](20261210-desktop-diagnostics-rpc_RU.md)

Status: **Implemented** (2026-12-10).

## Goal

Surface non-sensitive runtime diagnostics (active table renderer `cdp` vs `pillow` vs `disabled`, Chromium availability, and `sessions_resume_full_tail` flag) through the Hermes v1.0.0 read-only `status` RPC and display the table renderer badge in Hermes Desktop (`desktop/plugin.js`).

## Requirements

- **DSP-001 — Extended `_plugin_status_rpc` payload:** `_plugin_status_rpc` in `adapter.py` adds three read-only fields with zero secrets, paths, or PII:
  - `sessions_resume_full_tail` (`bool`, default `True`);
  - `chromium_available` (`bool`, derived via read-only `mixins.table_cdp._resolve_browser()`, never launching or installing Chromium);
  - `table_renderer` (`"disabled"` when `table_as_image=False`, `"cdp"` when `table_as_image=True` and `chromium_available=True`, otherwise `"pillow"`).
- **DSP-002 — Desktop header badge:** `desktop/plugin.js` displays a compact read-only badge (`CDP` or `Pillow`) next to the transport badge when `pluginStatus.table_as_image` is enabled, with localized EN/RU tooltips and silent no-op fallback when RPC `status` is unavailable.
- **DSP-003 — Regression tests:** `tests/test_olympus_compat.py` asserts all three renderer states (`cdp`, `pillow`, `disabled`), `sessions_resume_full_tail` default/override, and confirms no filesystem paths or secrets leak in the RPC response.
