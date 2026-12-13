# Micro-Spec: Timed `/mute` & Optional Large-Table CSV Export (MTC-001–003)

[Russian version](20261213-timed-mute-and-table-csv_RU.md)

Status: **Implemented** (2026-12-13).

## Goal

Allow users to mute the bot in a chat for a bounded duration (`/mute 30m`, `/mute 2h`, `/mute 1d`, `/unmute`), and optionally attach a UTF-8 BOM `.csv` file alongside PNG tables when row count meets `MAX_TABLE_CSV_MIN_ROWS`.

## Requirements

- **MTC-001 — Timed `/mute <duration>` and `/unmute`:** `parse_mute_duration` accepts `<N>s|m|h|d` between 10 seconds and 7 days. `/mute <duration>` sets a per-chat expiry in `_chat_muted_until` and suppresses non-mute inbound messages until expiry, after which the chat automatically unmutes. `/unmute` or `/mute off` cancels the timer immediately; bare `/mute` without arguments preserves Core behavior (or cancels an active local timer).
- **MTC-002 — Optional large-table `.csv` export (`MAX_TABLE_CSV_MIN_ROWS`):** Configurable via `MAX_TABLE_CSV_MIN_ROWS` env / `platforms.max.table_csv_min_rows` YAML / `plugin.yaml` `config_schema` (default `0` = disabled). When `> 0` and a rendered Markdown table has at least that many data rows, the adapter exports UTF-8-SIG CSV (`table-N.csv`) via `send_document` and removes the temp file in `finally`.
- **MTC-003 — Regression tests:** `tests/test_timed_mute_and_table_csv.py` verifies duration parsing, timed mute suppression, auto-expiry, `/unmute`, CSV formatting with Cyrillic/BOM, and threshold gating.
