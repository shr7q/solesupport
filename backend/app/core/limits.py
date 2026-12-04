"""Abuse and spend protection for the public demo.

- `SlidingWindowLimiter`: in-memory per-key request limits (one API process; the voice worker
  has its own instance for voice turns). Restarting a process resets its counters, which is
  acceptable for a demo; a shared store would be needed for several replicas.
- `daily_spend_usd`: today's recorded model spend (UTC day), summed from `turn.completed`
  traces, so the cap holds across chat, voice and process restarts.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime

import asyncpg

from app.core.errors import AppError


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic):
        self.limit, self.window_s, self._clock = limit, window_s, clock
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str) -> float | None:
        """Record a request. Returns None if allowed, else seconds until a slot frees up."""
        if self.limit <= 0:
            return None  # disabled
        now = self._clock()
        q = self._hits.setdefault(key, deque())
        while q and q[0] <= now - self.window_s:
            q.popleft()
        if len(q) >= self.limit:
            return max(0.0, q[0] + self.window_s - now)
        q.append(now)
        if len(self._hits) > 10_000:  # bound memory: drop keys with no recent hits
            for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - self.window_s]:
                del self._hits[k]
        return None

    def check(self, key: str, what: str) -> None:
        wait = self.hit(key)
        if wait is not None:
            raise AppError(
                "rate_limited",
                f"Too many {what}. Please wait {max(1, math.ceil(wait))} seconds and try again.",
                status=429,
                retryable=True,
            )


async def daily_spend_usd(conn: asyncpg.Connection, now: datetime | None = None) -> float:
    now = now or datetime.now(UTC)
    start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    total = await conn.fetchval(
        "select coalesce(sum((sanitized_payload->'usage'->>'cost_usd')::numeric), 0)"
        " from trace_events where type = 'turn.completed' and created_at >= $1",
        start,
    )
    return float(total)


BUDGET_MESSAGE = (
    "This demo has reached its daily usage limit, so I can't answer new questions right now. "
    "Please try again tomorrow."
)
