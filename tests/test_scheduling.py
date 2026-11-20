"""Unit tests for the Redis-backed poll schedule and its locks."""

from __future__ import annotations

from typing import Any, Self

import pytest
from app.scheduler import PollScheduler
from app.scheduling import (
    DUE_KEY,
    initial_score,
    is_late,
    next_score,
    reconcile_schedule,
    release_lock,
    schedule_next,
    take_due,
    try_lock,
)


class FakeRedis:
    """The small sorted-set/lock surface the scheduler uses."""

    def __init__(self) -> None:
        self.zsets: dict[str, dict[str, float]] = {}
        self.kv: dict[str, str] = {}

    async def zadd(self, key: str, mapping: dict[str, float]) -> int:
        series = self.zsets.setdefault(key, {})
        added = 0
        for member, score in mapping.items():
            if member not in series:
                added += 1
            series[str(member)] = float(score)
        return added

    async def zrange(self, key: str, start: int, end: int) -> list[str]:
        rows = sorted(self.zsets.get(key, {}).items(), key=lambda row: row[1])
        members = [member for member, _ in rows]
        if end == -1:
            return members[start:]
        return members[start : end + 1]

    async def zrangebyscore(
        self,
        key: str,
        minimum: float | str,
        maximum: float | str,
        *,
        start: int = 0,
        num: int | None = None,
        withscores: bool = False,
    ) -> list[Any]:
        low = float("-inf") if minimum == "-inf" else float(minimum)
        high = float("inf") if maximum == "+inf" else float(maximum)
        rows = sorted(self.zsets.get(key, {}).items(), key=lambda row: row[1])
        rows = [row for row in rows if low <= row[1] <= high]
        if num is not None:
            rows = rows[start : start + num]
        else:
            rows = rows[start:]
        if withscores:
            return [(member, score) for member, score in rows]
        return [member for member, _ in rows]

    async def zrem(self, key: str, *members: str) -> int:
        series = self.zsets.setdefault(key, {})
        return sum(1 for member in members if series.pop(str(member), None) is not None)

    async def zcard(self, key: str) -> int:
        return len(self.zsets.get(key, {}))

    async def set(
        self, key: str, value: str, *, nx: bool = False, ex: int | None = None
    ) -> bool:
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        return True

    async def eval(self, script: str, numkeys: int, key: str, token: str) -> int:
        if self.kv.get(key) == token:
            del self.kv[key]
            return 1
        return 0


class FakeSession:
    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False


class FakeSessionFactory:
    def __call__(self) -> FakeSession:
        return FakeSession()


class FakePool(FakeRedis):
    def __init__(self) -> None:
        super().__init__()
        self.jobs: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    async def enqueue_job(
        self, function: str, *args: Any, **kwargs: Any
    ) -> object:
        self.jobs.append((function, args, kwargs))
        return object()


def test_initial_score_spreads_within_interval() -> None:
    scores = {initial_score(60, now=1000.0) for _ in range(50)}
    assert all(1000.0 <= score <= 1030.0 for score in scores)
    assert len(scores) > 1


def test_next_score_keeps_cadence_and_resets_when_late() -> None:
    assert next_score(1000.0, 60, now=1010.0) == 1060.0
    assert next_score(1000.0, 60, now=1200.0) == 1260.0


def test_is_late_uses_bounded_grace() -> None:
    assert is_late(1000.0, 1005.0, 60) is False
    assert is_late(1000.0, 1011.0, 60) is True
    assert is_late(1000.0, 1006.0, 5) is True
    assert is_late(1000.0, 1005.0, 5) is False


@pytest.mark.asyncio
async def test_reconcile_adds_new_and_drops_stale_devices() -> None:
    redis = FakeRedis()
    await redis.zadd(DUE_KEY, {"1": 900.0, "9": 800.0})

    await reconcile_schedule(redis, {1: 60, 2: 60}, now=1000.0)

    assert "9" not in redis.zsets[DUE_KEY]
    assert redis.zsets[DUE_KEY]["1"] == 900.0
    assert 1000.0 <= redis.zsets[DUE_KEY]["2"] <= 1030.0


@pytest.mark.asyncio
async def test_take_due_is_earliest_deadline_first() -> None:
    redis = FakeRedis()
    await redis.zadd(DUE_KEY, {"3": 1050.0, "1": 1010.0, "2": 1010.0})

    due = await take_due(redis, now=1050.0)

    assert [poll.device_id for poll in due] == [1, 2, 3]
    assert [poll.due_at for poll in due] == [1010.0, 1010.0, 1050.0]


@pytest.mark.asyncio
async def test_schedule_next_advances_only_due_devices() -> None:
    redis = FakeRedis()
    await redis.zadd(DUE_KEY, {"1": 1000.0, "2": 1000.0})

    due = await take_due(redis, now=1000.0)
    await schedule_next(redis, due[:1], {1: 60, 2: 60}, now=1000.0)

    assert redis.zsets[DUE_KEY]["1"] == 1060.0
    assert redis.zsets[DUE_KEY]["2"] == 1000.0


@pytest.mark.asyncio
async def test_device_lock_is_exclusive_and_token_checked() -> None:
    redis = FakeRedis()

    assert await try_lock(redis, 7, "worker-a", ttl_seconds=30) is True
    assert await try_lock(redis, 7, "worker-b", ttl_seconds=30) is False

    await release_lock(redis, 7, "worker-b")
    assert await try_lock(redis, 7, "worker-b", ttl_seconds=30) is False

    await release_lock(redis, 7, "worker-a")
    assert await try_lock(redis, 7, "worker-b", ttl_seconds=30) is True


@pytest.mark.asyncio
async def test_tick_enqueues_due_devices_in_deadline_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = FakePool()

    async def schedule(_session: FakeSession) -> list[tuple[int, int]]:
        return [(1, 60), (2, 60)]

    monkeypatch.setattr("app.scheduler.list_poll_schedule", schedule)
    scheduler = PollScheduler(redis, FakeSessionFactory(), tick_seconds=2)  # type: ignore[arg-type]

    await scheduler.tick(now=1000.0)
    redis.zsets[DUE_KEY] = {"1": 1050.0, "2": 1040.0}

    enqueued = await scheduler.tick(now=1100.0)

    assert enqueued == [2, 1]
    poll_jobs = [job for job in redis.jobs if job[0] == "poll_device_job"]
    assert [job[1][0] for job in poll_jobs] == [2, 1]
    assert poll_jobs[0][2]["_job_id"] == "poll:2:1040"
    assert "discovery_job" in {job[0] for job in redis.jobs}
    assert "topology_job" in {job[0] for job in redis.jobs}
