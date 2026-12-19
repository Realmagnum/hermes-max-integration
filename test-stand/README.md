# MAX Deployment Test Stand (`MTS-001–008`)

[Russian version](README_RU.md)

Isolated, loopback-only test stand for validating `hermes-max-integration` against a deterministic local MAX Bot API + CDN simulator without production bot tokens, real recipients, or public webhooks.

> **Scope note:** A local simulator verifies the plugin's wire contract, routing, auth, media upload sequence, SSRF guard, and error handling. It does **not** prove live MAX delivery or future upstream MAX API changes.

## Components

| File | Role |
|---|---|
| `max_simulator.py` | Stateful loopback-only `aiohttp` server implementing the 15 MAX Bot API + CDN endpoints used by the plugin, plus a `X-Stand-Key`-protected `/_stand/*` control API (reset, enqueue updates, webhook delivery, request inspection with redacted `Authorization`, and N-shot fault injection). |
| `site/sitecustomize.py` | Final HTTP transport boundary activated only when `HERMES_MAX_STAND_URL` is set and `test-stand/site` is on `PYTHONPATH`. Routes MAX API and CDN hosts to loopback, allows loopback directly, and **blocks all other outbound hosts fail-closed**. Production plugin code and security guards stay unmodified. |
| `fake_llm.py` | Deterministic loopback-only OpenAI-compatible server (`/v1/models`, `/v1/chat/completions`, streaming & non-streaming) for full gateway runs without real LLM keys. |
| `adapter_harness.py` | Isolated child process loading the unmodified plugin package via `importlib` (matching Hermes plugin loading) and exposing a loopback control endpoint for `run_smoke.py`. |
| `run_smoke.py` | Executes `MTS-002–008` scenarios against `max_simulator.py`, verifies secret redaction, supports `--inject-failure <ID>`, and writes JSON + Markdown reports. |
| `run_clean_install.sh` | Disposable Linux clean-install runner (`MTS-001`): fetches upstream Hermes Core, resolves immutable SHA, installs Core + plugin via `hermes plugins install ... --enable`, fails on dependency-preparation warnings even on exit `0`, and runs `run_smoke.py`. |
| `fixtures.py` | Self-contained MAX update payload builders and secret redaction (no `pytest` dependency). |

## Quick start

Run the automated smoke suite (works on Linux, macOS, and Windows):

```bash
python test-stand/run_smoke.py --json-out report.json --md-out report.md
```

Verify failure reporting (`MTS-008`, exits non-zero):

```bash
python test-stand/run_smoke.py --inject-failure MTS-003 --json-out fail.json
```

Run the simulator standalone for manual/interactive testing:

```bash
python test-stand/max_simulator.py --port 18080 --bot-token test-tok --stand-key test-key
```

Run a full clean-install smoke in a disposable Linux environment (`MTS-001`):

```bash
bash test-stand/run_clean_install.sh --core-ref v1.0.0 --report-dir ./reports
```

## Control API (`/_stand/*`)

All control endpoints require the `X-Stand-Key` header and are only exposed on loopback (`127.0.0.1` / `::1` / `localhost`).

| Method & Path | Description |
|---|---|
| `GET /_stand/health` | Health check and counters |
| `POST /_stand/reset` | Reset all messages, updates, subscriptions, uploads, requests, and faults |
| `POST /_stand/updates` | Enqueue one or more MAX updates (wakes waiting `GET /updates` polls) |
| `POST /_stand/deliver-webhook` | POST an update to a loopback webhook URL with optional `secret` |
| `GET /_stand/requests` | Inspect captured API/CDN requests (`Authorization` is always redacted) |
| `GET /_stand/state` | Snapshot of simulator state |
| `POST /_stand/faults` | Inject `status`, `headers`, `body`, `delay_ms`, `soft_error`, or `upload_url_override` |

## Contract coverage

- `MTS-001` — `run_clean_install.sh` (clean upstream Core + `hermes plugins install --enable` + admission guard)
- `MTS-002` — loopback connection (`/me`, `/me/commands`, stale subscription cleanup, zero blocked egress)
- `MTS-003` — polling single delivery and marker progression (no replay)
- `MTS-004` — local webhook mode with valid (`200`) and invalid (`401`/`403`) secrets
- `MTS-005` — owner vs foreign command and inline callback (`/maxsettings` in a group chat)
- `MTS-006` — `POST`/`PUT /messages`, two-step upload (SHA-256 verified, no `Authorization` leak to CDN), and rejection of `https://evil.example.com/upload` by production SSRF guard
- `MTS-007` — fault injection (`401` on `/me`, `429` recovery on `/updates`, `500` and HTTP 200 `success: false` on `/messages`)
- `MTS-008` — redacted JSON/Markdown reports with plugin/Core SHAs and nonzero failure exit code
- `MTS-009` — group allowlist, `MAX_GROUP_ADMIN_USERS` guard, and exec approval `POST /answers` (`GRP-LIVE-01` / `AUD-LIVE` wire twin)
- `MTS-010` — webhook telemetry auth (`/metrics`, `/health?metrics=1`) and WAV→Ogg/Opus voice upload (`AUD-LIVE` wire twin)
- `MTS-011` — status panel `PUT /chats/{id}/pin`, in-place `PUT /messages`, and `panel:refresh` callback (`SP-LIVE` wire twin)

## Scheduling

No scheduled CI job is enabled by default to avoid running unprovisioned external installs on shared runners. On an isolated Linux runner/VM, run `test-stand/run_clean_install.sh` daily via cron or a dedicated GitHub Actions `schedule` workflow.
