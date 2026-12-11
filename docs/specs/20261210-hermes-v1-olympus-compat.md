# Hermes Agent v1.0.0 (Olympus) Compatibility & Enhancements — Micro-Spec

Source: [Hermes Agent v1.0.0 — The Olympus Release](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.0) (`2e0157dd930767521e3f9ed1a7f61a7b59a0576d`, 2026-12-08)
Baseline: plugin `590082f091e3fdefdefa9237131fdd6c605a004e`; live plugin operation on Hermes v1.0.0 confirmed on `srv-test` (2026-12-10)
Intent / in scope: pin CI `CURRENT_CORE_SHA` to Hermes v1.0.0, fix the Linux `chmod` regression in `test_table_cdp.py`, adopt key v1.0.0 plugin platform surfaces (`config_schema` for `hermes plugins config`, `/mute` slash command, `ctx.register_rpc("status", ...)` for Desktop status), and verify hot-reload `connect -> disconnect -> connect` cleanup without breaking minimum Core 0.21.4.
Non-goals / invariants: no Core patches; no breaking changes to minimum Core 0.21.4 (`>=0.21.4`) or baseline Core fixtures; RPC status method is strictly read-only and never exposes tokens, secrets, or user PII.
Assumptions / dependencies: `ctx.register_rpc` is available on Hermes v1.0.0+ and absent on Core 0.21.4, so registration must be feature-detected (`hasattr(ctx, "register_rpc")`). Desktop UI falls back silently when `plugin.max-platform.status` is unavailable.

| ID | Trigger / context | Required result | Acceptance / code anchors | Implementation | Verification |
|---|---|---|---|---|---|
| OLY-001 | CI runs `test-current-core` against Hermes v1.0.0 | `CURRENT_CORE_SHA` pins `2e0157dd930767521e3f9ed1a7f61a7b59a0576d` (v1.0.0); `test_minimum_core_uses_legacy_browser_override` sets executable mode on Linux; `docs/external-claims.md` records v1.0.0 compatibility | `.github/workflows/ci.yml`, `tests/test_table_cdp.py`, `tests/test_ci_pinned_core.py`, `docs/external-claims.md` | Implemented | Verified 2026-12-10 |
| OLY-002 | User runs `hermes plugins config max-platform` or `hermes plugins validate` | `plugin.yaml` declares valid `config_schema` entries (`bool`/`str`/`int`/`float`) matching adapter config keys; schema validation passes | `plugin.yaml`, `tests/test_olympus_compat.py` | Implemented | Verified 2026-12-10 |
| OLY-003 | MAX user invokes `/mute` or gateway hot-reloads the MAX channel | `/mute` is registered in `MAX_BOT_COMMANDS` (21/32); `disconnect()` cancels `_voice_after_text_tasks` and `_client_retire_tasks` cleanly so repeated `connect -> disconnect -> connect` leaks nothing | `adapter.py`, `README.md`, `README_RU.md`, `tests/test_olympus_compat.py` | Implemented | Verified 2026-12-10 |
| OLY-004 | Desktop plugin requests status on Hermes v1.0.0+ (or older Core without RPC) | Python plugin registers `ctx.register_rpc("status", ...)` when supported, returning safe non-secret metadata (`platform`, `version`, `transport`, `table_as_image`, `table_layout`, `voice_after_text`); `desktop/plugin.js` displays optional status badge and degrades silently if RPC is missing | `__init__.py`, `adapter.py`, `desktop/plugin.js`, `tests/desktop_locale_harness.cjs`, `tests/test_olympus_compat.py` | Implemented | Verified 2026-12-10 |
| OLY-005 | Post-v1.0.0 follow-ups tracked in backlog | Desktop redesigned UI visual check, `ctx.post_card` integration, migrating remaining `[PRIVATE]` imports to `plugin_api.json` equivalents, and catalog PR update are tracked explicitly | `BACKLOG.md`, `BACKLOG_RU.md` | Implemented | Verified 2026-12-10 |
| OLY-006 | User installs plugin or runs `hermes gateway setup` without bundled Chromium | `after-install*.md` and `plugin.yaml` recommend `hermes pm install chromium`; `interactive_setup()` defaults PNG table rendering and missing-Chromium download to `Yes` (`True`), invokes `hermes pm install chromium` on approval, and degrades cleanly to Pillow fallback on decline or failure | `after-install.md`, `after-install_RU.md`, `plugin.yaml`, `adapter.py`, `tests/test_olympus_compat.py` | Implemented | Verified 2026-12-10 |

## Evidence and handoff

- Live report (2026-12-10): user confirmed `max-platform` runs on Hermes Agent v1.0.0 on `srv-test`.
- Static import audit against `NousResearch/hermes-agent@v1.0.0` (`hermes_cli/data/plugin_api.json`): 36 public imports, 19 private-import warnings; `tools/tts_text_normalize.py` was removed in v1.0.0 and is already guarded by `adapter.py`'s fallback.
- Automated verification targets: `pytest tests/test_olympus_compat.py tests/test_table_cdp.py tests/test_ci_pinned_core.py`, `node tests/desktop_locale_harness.cjs`, `ruff check`, and all four documentation verification scripts.

## Post-adoption audit (2026-12-11)

- **`ctx.post_card` evaluation:** `hermes_cli/plugins_context.py` on Hermes `v1.0.0` (`2e0157dd93`) does not expose `ctx.post_card`; read-only Desktop diagnostics remain served via `ctx.register_rpc("status", _plugin_status_rpc)` (`OLY-005`, `DSP-001–003`).
- **Private Core imports audit:** `agent.redact` is not used in the plugin; `StandaloneSendPolicy` and `tools.tts_text_normalize._strip_markdown_for_tts` are guarded with `try/except ImportError` fallbacks for Core `0.21.4`..`v1.0.0`; `hermes_cli.setup` is imported lazily inside `interactive_setup()`. No incompatible private imports remain on the runtime path.
