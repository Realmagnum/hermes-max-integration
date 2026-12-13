# Micro-Spec: Outbound Per-Chat & Global Rate Limiter with Critical Lane (RLIM-001–003)

[Russian version](20261213-outbound-rate-limiter_RU.md)

Status: **Implemented** (2026-12-13).

## Goal

Prevent `429 Too Many Requests` bursts under concurrent streaming, media batches, and cron sends by enforcing MAX's outbound rate envelope (default 2 req/s per chat, 30 req/s global) while keeping execution approvals and clarify prompts on a fast critical lane.

## Requirements

- **RLIM-001 — `OutboundRateLimiter` (`mixins/rate_limit.py`):** Token-bucket limiter with configurable `per_chat_rate` (default `2.0` req/s, `MAX_RATE_PER_CHAT`) and `global_rate` (default `30.0` req/s, `MAX_RATE_GLOBAL`). Bounds per-chat state to 1024 entries by pruning idle buckets.
- **RLIM-002 — Critical priority lane:** Calls with `priority="critical"` bypass the per-chat bucket and only respect the 30 req/s global MAX ceiling. Used for `_send_exec_approval_prompt` and clarify prompts via `_post_interactive(..., priority="critical")`.
- **RLIM-003 — Integration & tests:** Wired into `MaxAdapter.send()` and `ButtonsMixin._post_interactive()`. `tests/test_outbound_rate_limiter.py` verifies per-chat pacing, global pacing, critical bypass, and idle bucket pruning.
