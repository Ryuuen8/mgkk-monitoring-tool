"""Due-time poll scheduler.

Loads the active device schedule from PostgreSQL into a Redis sorted set of
due times and enqueues one arq job per due device. Jobs are per device, so a
slow device only ever occupies its own worker slot. Discovery and topology
maintenance are scheduled the same way, as low-frequency system jobs.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Protocol

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from dotenv import load_dotenv
from prometheus_client import start_http_server
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.session import SessionLocal
from app.scheduler_metrics import QUEUE_DEPTH, SCHEDULER_HEARTBEAT
from app.scheduling import (
    reconcile_schedule,
    schedule_next,
    take_due,
    take_due_system_jobs,
)
from app.services.discovery import recover_interrupted_runs
from app.worker import list_poll_schedule

load_dotenv()

logger = logging.getLogger(__name__)

DEFAULT_SCHEDULER_TICK_SECONDS = 2.0
DEFAULT_DISCOVERY_TICK_SECONDS = 30.0
DEFAULT_TOPOLOGY_REFRESH_SECONDS = 300.0


class JobPool(Protocol):
    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> Any: ...


def _env_number(name: str, default: float) -> float:
    try:
        return max(0.1, float(os.getenv(name, str(default))))
    except ValueError:
        return default


class PollScheduler:
    def __init__(
        self,
        pool: ArqRedis,
        session_factory: async_sessionmaker[AsyncSession] = SessionLocal,
        *,
        tick_seconds: float = DEFAULT_SCHEDULER_TICK_SECONDS,
        discovery_interval: float = DEFAULT_DISCOVERY_TICK_SECONDS,
        topology_interval: float = DEFAULT_TOPOLOGY_REFRESH_SECONDS,
    ) -> None:
        self.pool = pool
        self.session_factory = session_factory
        self.tick_seconds = tick_seconds
        self.discovery_interval = discovery_interval
        self.topology_interval = topology_interval

    async def tick(self, *, now: float | None = None) -> list[int]:
        moment = time.time() if now is None else now
        async with self.session_factory() as session:
            schedule = dict(await list_poll_schedule(session))

        await reconcile_schedule(self.pool, schedule, now=moment)
        due = await take_due(self.pool, now=moment)
        enqueued: list[int] = []
        for poll in due:
            interval = schedule.get(poll.device_id)
            if interval is None:
                continue
            job = await self.pool.enqueue_job(
                "poll_device_job",
                poll.device_id,
                poll.due_at,
                interval,
                _job_id=f"poll:{poll.device_id}:{int(poll.due_at)}",
            )
            if job is not None:
                enqueued.append(poll.device_id)
        await schedule_next(self.pool, due, schedule, now=moment)

        system = await take_due_system_jobs(
            self.pool,
            {
                "discovery": self.discovery_interval,
                "topology": self.topology_interval,
            },
            now=moment,
        )
        for name in system:
            timeout = 3600 if name == "discovery" else 600
            await self.pool.enqueue_job(
                f"{name}_job", _job_id=f"{name}:{int(moment)}", _job_timeout=timeout
            )
        QUEUE_DEPTH.labels("arq").set(await self.pool.zcard("arq:queue"))
        SCHEDULER_HEARTBEAT.set(moment)
        return enqueued


async def run_scheduler(
    *,
    pool: ArqRedis | None = None,
    session_factory: async_sessionmaker[AsyncSession] = SessionLocal,
) -> None:
    owns_pool = pool is None
    if pool is None:
        dsn = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        pool = await create_pool(RedisSettings.from_dsn(dsn))
    try:
        recovered = await recover_interrupted_runs(session_factory)
        if recovered:
            logger.warning(
                "Marked %d interrupted discovery run(s) as failed", recovered
            )
    except Exception:
        logger.exception("Discovery recovery failed")

    scheduler = PollScheduler(
        pool,
        session_factory,
        tick_seconds=_env_number(
            "SCHEDULER_TICK_SECONDS", DEFAULT_SCHEDULER_TICK_SECONDS
        ),
        discovery_interval=_env_number(
            "DISCOVERY_TICK_SECONDS", DEFAULT_DISCOVERY_TICK_SECONDS
        ),
        topology_interval=_env_number(
            "TOPOLOGY_REFRESH_SECONDS", DEFAULT_TOPOLOGY_REFRESH_SECONDS
        ),
    )
    logger.info("Poll scheduler started (tick=%.1fs)", scheduler.tick_seconds)
    try:
        while True:
            try:
                enqueued = await scheduler.tick()
                if enqueued:
                    logger.info("Enqueued %d poll job(s)", len(enqueued))
            except Exception:  # keep scheduling across DB/Redis blips
                logger.exception("Scheduler tick failed")
            await asyncio.sleep(scheduler.tick_seconds)
    finally:
        if owns_pool:
            await pool.close()


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    metrics_port = int(os.getenv("SCHEDULER_METRICS_PORT", "9102"))
    start_http_server(metrics_port)
    logger.info("Scheduler metrics listening on :%d", metrics_port)
    asyncio.run(run_scheduler())


if __name__ == "__main__":
    main()
