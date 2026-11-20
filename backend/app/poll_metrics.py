"""Metrics for the poll scheduler and its arq workers.

Labels stay low-cardinality: profile, collector and result. Device identity is
deliberately absent, so a large inventory never multiplies these series.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

POLL_DURATION = Histogram(
    "poll_duration_seconds",
    "Wall-clock time to complete one device poll",
    ("profile", "collector"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 10, 20, 30, 60, 120, 300),
)

POLL_SCHEDULE_LAG = Histogram(
    "poll_schedule_lag_seconds",
    "Delay between a poll's due time and the moment it started",
    ("profile",),
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600),
)

POLLS = Counter(
    "polls",
    "Poll jobs that finished, by outcome",
    ("profile", "collector", "result"),
)

POLL_MISSED = Counter(
    "poll_missed",
    "Scheduled polls that did not run on time",
    ("profile", "reason"),
)

POLL_JOB_FAILURES = Counter(
    "poll_job_failures",
    "Poll jobs that raised before finishing",
    ("function",),
)

WORKER_HEARTBEAT = Gauge(
    "poller_worker_heartbeat_timestamp_seconds",
    "Unix time of the last poller worker heartbeat",
)

WORKER_ACTIVE = Gauge(
    "poller_worker_jobs_active",
    "Poll jobs currently running in this worker",
)
