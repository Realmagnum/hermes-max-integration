"""Tests for outbound per-chat/global rate limiter with critical lane (RLIM-001..003)."""
from __future__ import annotations

import pytest
from max.mixins.rate_limit import OutboundRateLimiter


@pytest.mark.asyncio
async def test_rlim_001_per_chat_pacing_and_independent_chats():
    now = [100.0]
    slept: list[float] = []

    async def fake_sleep(d: float) -> None:
        slept.append(d)
        now[0] += d

    limiter = OutboundRateLimiter(per_chat_rate=2.0, global_rate=30.0, clock=lambda: now[0], sleeper=fake_sleep)
    # First 2 messages to chat A consume initial burst immediately
    assert await limiter.acquire("user:1") == 0.0
    assert await limiter.acquire("user:1") == 0.0
    # 3rd message to chat A must wait 0.5s
    wait = await limiter.acquire("user:1")
    assert wait == pytest.approx(0.5, abs=1e-6)
    assert len(slept) == 1
    # Message to another chat B is unaffected by chat A's bucket
    assert await limiter.acquire("user:2") == 0.0


@pytest.mark.asyncio
async def test_concurrent_reservations_are_serialized():
    import asyncio

    now = [100.0]

    async def no_sleep(d: float) -> None:
        return None

    limiter = OutboundRateLimiter(per_chat_rate=2.0, global_rate=30.0, clock=lambda: now[0], sleeper=no_sleep)
    assert await limiter.acquire("user:1") == 0.0
    assert await limiter.acquire("user:1") == 0.0
    waits = await asyncio.gather(
        limiter.acquire("user:1"),
        limiter.acquire("user:1"),
    )
    assert waits == [pytest.approx(0.5, abs=1e-6), pytest.approx(1.0, abs=1e-6)]


@pytest.mark.asyncio
async def test_rlim_002_critical_priority_bypasses_per_chat_bucket():
    now = [100.0]

    async def fake_sleep(d: float) -> None:
        now[0] += d

    limiter = OutboundRateLimiter(per_chat_rate=1.0, global_rate=30.0, clock=lambda: now[0], sleeper=fake_sleep)
    assert await limiter.acquire("user:42") == 0.0
    assert await limiter.acquire("user:42") == 0.0
    # Normal call would wait 1.0s, but critical (approval/clarify) goes through immediately
    assert await limiter.acquire("user:42", priority="critical") == 0.0


@pytest.mark.asyncio
async def test_rlim_003_idle_bucket_pruning_keeps_memory_bounded():
    now = [1000.0]

    async def fake_sleep(d: float) -> None:
        now[0] += d

    limiter = OutboundRateLimiter(per_chat_rate=2.0, global_rate=10000.0, clock=lambda: now[0], sleeper=fake_sleep)
    for i in range(limiter.MAX_CHAT_BUCKETS + 50):
        now[0] += 0.001
        await limiter.acquire(f"user:{i}")
    assert len(limiter._chats) <= limiter.MAX_CHAT_BUCKETS


@pytest.mark.asyncio
async def test_rlim_003_edit_delete_and_media_acquire_rate_limit(make_adapter, max_api):
    from unittest.mock import AsyncMock

    a = make_adapter()
    a._rate_limiter.acquire = AsyncMock()
    await a.delete_message("user:42", "mid-1")
    await a.send_image("user:42", "https://example.com/a.png")
    await a._send_attachment_body("user:42", {"text": "x", "attachments": []})
    assert a._rate_limiter.acquire.await_count >= 3
