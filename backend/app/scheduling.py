"""Redis-backed poll scheduling shared by the scheduler and poller workers.

Due times live in a sorted set (device id -> epoch seconds). The scheduler
enqueues one arq job per due device, so a slow poll occupies its own worker
slot and never delays another device's slot. A short per-device lock in Redis
stops overlapping polls when a worker is slow or a second scheduler starts.
"""

from __future__ import annotations

import random
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import cast

from redis.asyncio import Redis

DUE_KEY = "polls:due"
SYSTEM_KEY = "polls:system"
LOCK_PREFIX = "polls:lock:"
MISSED_GRACE_SECONDS = 10.0
MAX_DUE_PER_TICK = 500
_INITIAL_SPREAD_SECONDS = 30.0

_RELEASE_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


@dataclass(frozen=True)
class DuePoll:
    device_id: int
    due_at: float


def initial_score(interval_seconds: int, *, now: float) -> float:
    """Spread first polls out so a worker restart does not burst every device."""
    spread = min(float(interval_seconds), _INITIAL_SPREAD_SECONDS)
    return now + random.uniform(0.0, max(0.0, spread))


def next_score(due_at: float, interval_seconds: int, *, now: float) -> float:
    """Keep the cadence; restart from now when the queue fell behind."""
    candidate = due_at + interval_seconds
    if candidate <= now:
        return now + float(interval_seconds)
    return candidate


def is_late(due_at: float, started_at: float, interval_seconds: int) -> bool:
    grace = min(float(interval_seconds), MISSED_GRACE_SECONDS)
    return started_at - due_at > grace


async def reconcile_schedule(
    redis: Redis, schedule: dict[int, int], *, now: float
) -> None:
    """Add new devices and drop devices that were deleted or disabled."""
    members = await redis.zrange(DUE_KEY, 0, -1)
    known = {int(member) for member in members}
    stale = sorted(known - set(schedule))
    if stale:
        await redis.zrem(DUE_KEY, *(str(device_id) for device_id in stale))
    missing = sorted(set(schedule) - known)
    if missing:
        await redis.zadd(
            DUE_KEY,
            {
                str(device_id): initial_score(schedule[device_id], now=now)
                for device_id in missing
            },
        )


async def take_due(
    redis: Redis, *, now: float, limit: int = MAX_DUE_PER_TICK
) -> list[DuePoll]:
    rows = await redis.zrangebyscore(
        DUE_KEY, "-inf", now, start=0, num=limit, withscores=True
    )
    return [DuePoll(int(member), float(score)) for member, score in rows]


async def schedule_next(
    redis: Redis,
    polls: list[DuePoll],
    schedule: dict[int, int],
    *,
    now: float,
) -> None:
    scores = {
        str(poll.device_id): next_score(
            poll.due_at, schedule[poll.device_id], now=now
        )
        for poll in polls
        if poll.device_id in schedule
    }
    if scores:
        await redis.zadd(DUE_KEY, scores)


async def take_due_system_jobs(
    redis: Redis, intervals: dict[str, float], *, now: float
) -> list[str]:
    """Return due maintenance jobs and advance their next due time."""
    members = {member for member in await redis.zrange(SYSTEM_KEY, 0, -1)}
    missing = sorted(set(intervals) - members)
    if missing:
        await redis.zadd(SYSTEM_KEY, {name: now for name in missing})
    rows = await redis.zrangebyscore(
        SYSTEM_KEY, "-inf", now, start=0, num=len(intervals) * 2, withscores=True
    )
    due = [member for member, _ in rows if member in intervals]
    if due:
        scores = {
            member: next_score(float(score), int(intervals[member]), now=now)
            for member, score in rows
            if member in intervals
        }
        await redis.zadd(SYSTEM_KEY, scores)
    return due


async def try_lock(
    redis: Redis, device_id: int, token: str, ttl_seconds: float
) -> bool:
    return bool(
        await redis.set(
            f"{LOCK_PREFIX}{device_id}", token, nx=True, ex=max(1, int(ttl_seconds))
        )
    )


async def release_key(redis: Redis, key: str, token: str) -> None:
    """Delete a named lock only when this worker still owns it."""
    await cast(
        Awaitable[object], redis.eval(_RELEASE_LOCK, 1, key, token)
    )


async def release_lock(redis: Redis, device_id: int, token: str) -> None:
    """Delete the lock only when this worker still owns it."""
    await release_key(redis, f"{LOCK_PREFIX}{device_id}", token)
