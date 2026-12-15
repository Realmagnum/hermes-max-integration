"""Outbound per-chat and global token-bucket rate limiter (RLIM-001..003)."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable


class _TokenBucket:
    __slots__ = ("capacity", "rate", "tokens", "updated_at")

    def __init__(self, rate: float, capacity: float, now: float) -> None:
        self.rate = max(0.0, float(rate))
        self.capacity = max(1.0, float(capacity))
        self.tokens = self.capacity
        self.updated_at = now

    def reserve(self, now: float) -> float:
        """Reserve 1 token; return seconds caller must sleep before sending.

        Reservations against a future-debt bucket are serialized: if a prior
        caller already reserved the next token at ``updated_at > now``, this
        caller's wait includes that existing debt plus one interval.
        """
        if self.rate <= 0:
            return 0.0
        interval = 1.0 / self.rate
        if now < self.updated_at:
            self.updated_at += interval
            return (self.updated_at - interval - now) + interval
        elapsed = max(0.0, now - self.updated_at)
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self.updated_at = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return 0.0
        deficit = 1.0 - self.tokens
        self.tokens = 0.0
        wait = deficit / self.rate
        self.updated_at = now + wait
        return wait


class OutboundRateLimiter:
    """Bounded token-bucket limiter for MAX Bot API outbound requests.

    Default limits match MAX API guidelines: 2 req/s per chat, 30 req/s global.
    ``priority="critical"`` (approvals, clarify, error notices) bypasses the
    per-chat bucket while still respecting the global ceiling.
    """

    MAX_CHAT_BUCKETS = 1024

    def __init__(
        self,
        per_chat_rate: float = 2.0,
        global_rate: float = 30.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], object] = asyncio.sleep,
    ) -> None:
        self._per_chat_rate = max(0.0, float(per_chat_rate))
        self._global_rate = max(0.0, float(global_rate))
        self._clock = clock
        self._sleeper = sleeper
        now = self._clock()
        self._global = _TokenBucket(self._global_rate, max(1.0, self._global_rate), now)
        self._chats: dict[str, _TokenBucket] = {}

    def _prune_idle(self, now: float) -> None:
        if len(self._chats) < self.MAX_CHAT_BUCKETS:
            return
        stale_cutoff = now - 300.0
        stale = [k for k, b in self._chats.items() if b.updated_at < stale_cutoff]
        for k in stale:
            self._chats.pop(k, None)
        if len(self._chats) >= self.MAX_CHAT_BUCKETS:
            oldest = sorted(self._chats.items(), key=lambda kv: kv[1].updated_at)[: len(self._chats) // 2]
            for k, _ in oldest:
                self._chats.pop(k, None)

    async def acquire(self, chat_id: str, *, priority: str = "normal") -> float:
        """Wait until sending to *chat_id* is allowed; return total waited seconds."""
        now = self._clock()
        global_wait = self._global.reserve(now)
        chat_wait = 0.0
        if priority != "critical" and self._per_chat_rate > 0 and chat_id:
            bucket = self._chats.get(chat_id)
            if bucket is None:
                self._prune_idle(now)
                bucket = _TokenBucket(self._per_chat_rate, max(2.0, self._per_chat_rate), now)
                self._chats[chat_id] = bucket
            chat_wait = bucket.reserve(now)
        delay = max(global_wait, chat_wait)
        if delay > 0:
            await self._sleeper(delay)
        return delay
