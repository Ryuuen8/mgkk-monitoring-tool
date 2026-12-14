"""Offline alert history, silences, and event publishing for standalone mode."""

import asyncio
import logging
import re
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import AlertEvent, AlertSilence, Device
from app.schemas.alerts import AlertmanagerAlert
from app.services import events

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _silence_read(silence: AlertSilence, now: datetime) -> dict[str, Any]:
    starts_at = _utc(silence.starts_at)
    ends_at = _utc(silence.ends_at)
    state = (
        "active"
        if starts_at <= now < ends_at
        else "pending"
        if now < starts_at
        else "expired"
    )
    return {
        "id": silence.id,
        "status": {"state": state},
        "startsAt": starts_at.isoformat(),
        "endsAt": ends_at.isoformat(),
        "createdBy": silence.created_by,
        "comment": silence.comment,
        "matchers": silence.matchers,
    }


async def store_alerts(payloads: list[dict[str, Any]]) -> None:
    """Persist Alertmanager-shaped alerts locally and publish visible changes."""
    from app.api.routes.alerts import _upsert_alert

    now = _now()
    published: list[dict[str, Any]] = []
    async with SessionLocal() as session:
        for payload in payloads:
            alert = AlertmanagerAlert.model_validate(
                {
                    **payload,
                    "status": "firing",
                }
            )
            if (
                alert.ends_at is not None
                and alert.starts_at is not None
                and alert.ends_at <= alert.starts_at
            ):
                alert.status = "resolved"
            event, suppressed = await _upsert_alert(session, alert, now)
            if alert.status == "firing" and alert.ends_at is not None:
                event.ends_at = alert.ends_at
            await session.flush()
            if not suppressed:
                published.append(
                    {
                        "type": (
                            "alert_resolved"
                            if event.status == "resolved"
                            else "alert_fired"
                        ),
                        "alert_id": str(event.public_id),
                        "alertname": event.alertname,
                        "device": event.device_name,
                        "device_id": event.labels.get("device_id"),
                        "site": event.site,
                        "severity": event.severity,
                        "status": event.status,
                        "summary": event.summary,
                    }
                )
        await session.commit()

    for item in published:
        event_type = str(item.pop("type"))
        await events.publish_event(event_type, item)


async def record_device_status(device: Device, is_alive: bool) -> None:
    """Create or resolve a local DeviceDown alert on reachability transitions."""
    if is_alive:
        async with SessionLocal() as session:
            active = await session.scalar(
                select(AlertEvent.id)
                .where(
                    AlertEvent.alertname == "DeviceDown",
                    AlertEvent.device_id == device.id,
                    AlertEvent.status == "firing",
                )
                .limit(1)
            )
        if active is None:
            return

    stamp = _now().isoformat()
    labels = {
        "alertname": "DeviceDown",
        "severity": "critical",
        "device": device.name,
        "device_id": str(device.public_id),
        "site": device.site.code if device.site is not None else "",
        "source": "poller",
    }
    await store_alerts(
        [
            {
                "status": "firing" if not is_alive else "resolved",
                "labels": labels,
                "annotations": {
                    "summary": (
                        f"{device.name} is unreachable"
                        if not is_alive
                        else f"{device.name} is reachable again"
                    ),
                    "description": (
                        "The device check failed."
                        if not is_alive
                        else "The device check succeeded."
                    ),
                },
                "startsAt": stamp,
                **({"endsAt": stamp} if is_alive else {}),
            }
        ]
    )


async def expire_due_alerts() -> None:
    now = _now()
    published: list[dict[str, Any]] = []
    async with SessionLocal() as session:
        rows = await session.scalars(
            select(AlertEvent).where(
                AlertEvent.status == "firing",
                AlertEvent.ends_at.is_not(None),
                AlertEvent.ends_at <= now,
            )
        )
        for event in rows:
            event.status = "resolved"
            if not event.suppressed:
                published.append(
                    {
                        "alert_id": str(event.public_id),
                        "alertname": event.alertname,
                        "device": event.device_name,
                        "device_id": event.labels.get("device_id"),
                        "site": event.site,
                        "severity": event.severity,
                        "status": event.status,
                        "summary": event.summary,
                    }
                )
        await session.commit()

    for item in published:
        await events.publish_event("alert_resolved", item)


async def run_expirer() -> None:
    while True:
        await expire_due_alerts()
        await asyncio.sleep(5)


async def create_silence(
    matchers: list[dict[str, Any]],
    starts_at: datetime,
    ends_at: datetime,
    *,
    created_by: str,
    comment: str,
) -> str:
    silence_id = str(uuid4())
    async with SessionLocal() as session:
        session.add(
            AlertSilence(
                id=silence_id,
                matchers=matchers,
                starts_at=starts_at,
                ends_at=ends_at,
                created_by=created_by,
                comment=comment,
            )
        )
        await session.commit()
    return silence_id


async def expire_silence(silence_id: str) -> None:
    async with SessionLocal() as session:
        silence = await session.get(AlertSilence, silence_id)
        if silence is None:
            from app.services.alertmanager import AlertmanagerError

            raise AlertmanagerError(f"Unknown silence: {silence_id}")
        silence.ends_at = _now()
        await session.commit()


async def list_silences() -> list[dict[str, Any]]:
    now = _now()
    async with SessionLocal() as session:
        rows = await session.scalars(
            select(AlertSilence).order_by(AlertSilence.starts_at.desc())
        )
        return [_silence_read(row, now) for row in rows]


def silence_matches(matchers: list[dict[str, Any]], labels: dict[str, str]) -> bool:
    for matcher in matchers:
        value = labels.get(str(matcher.get("name", "")), "")
        expected = str(matcher.get("value", ""))
        if matcher.get("isRegex", False):
            try:
                matches = re.fullmatch(expected, value)
            except re.error:
                logger.warning("Ignoring invalid local alert silence regex")
                return False
            if matches is None:
                return False
        elif value != expected:
            return False
    return bool(matchers)
