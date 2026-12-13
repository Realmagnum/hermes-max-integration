# Micro-Spec: Persistent Polling Marker & Quiet Hours (SQH-001–003)

[Russian version](20261213-polling-marker-and-quiet-hours_RU.md)

Status: **Implemented** (2026-12-13).

## Goal

Prevent lost updates across gateway restarts via at-least-once persistent long-polling markers, and silence nocturnal push notifications (`notify: false`) during configurable quiet hours (`MAX_QUIET_HOURS`).

## Requirements

- **SQH-001 — Persistent long-polling marker (at-least-once):** `_poll_loop` loads the last persisted `marker` from `<HERMES_HOME>/max_poll_state.json` (mode `0600` on POSIX, atomic replace) if younger than 24 hours, and persists the new `marker` only *after* all updates in the batch have been processed. Corrupt/missing files fall back safely to `0`.
- **SQH-002 — Quiet hours (`MAX_QUIET_HOURS`):** Accepts `HH:MM-HH:MM` (including overnight windows such as `23:00-08:00`, empty = disabled) via `MAX_QUIET_HOURS` env, `platforms.max.quiet_hours` YAML, and `plugin.yaml` `config_schema`. During quiet hours, outbound `send()` and standalone/cron messages set `"notify": false` in `POST /messages`.
- **SQH-003 — Regression tests:** `tests/test_polling_marker_and_quiet_hours.py` covers marker persistence, stale/corrupt fallback, overnight & same-day quiet windows, and `notify: false` wire output in both adapter and standalone paths.
