"""Metrics exported by the poll scheduler process."""

from __future__ import annotations

from prometheus_client import Gauge

QUEUE_DEPTH = Gauge(
    "poller_queue_depth",
    "Jobs waiting in the arq poll queue",
    ("queue",),
)

SCHEDULER_HEARTBEAT = Gauge(
    "poller_scheduler_heartbeat_timestamp_seconds",
    "Unix time of the last successful scheduler tick",
)
