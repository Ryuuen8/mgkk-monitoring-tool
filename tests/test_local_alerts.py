"""Offline alert persistence and silence behavior."""

from datetime import UTC, datetime, timedelta

import pytest
from app.db.base import Base
from app.models import AlertEvent, Device, DeviceCheckType, Site
from app.services import events, local_alerts
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
async def local_alert_db(monkeypatch: pytest.MonkeyPatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'alerts.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(local_alerts, "SessionLocal", session_factory)
    yield session_factory
    await engine.dispose()


async def test_local_alerts_are_persisted_resolved_and_published(
    local_alert_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    published: list[tuple[str, dict]] = []

    async def publish(event_type: str, payload: dict) -> None:
        published.append((event_type, payload))

    monkeypatch.setattr(events, "publish_event", publish)
    labels = {
        "alertname": "SyslogLinkDown",
        "severity": "warning",
        "device": "router-1",
        "source": "syslog",
        "interface": "GigabitEthernet0/1",
    }
    starts_at = datetime.now(UTC)

    await local_alerts.store_alerts(
        [
            {
                "labels": labels,
                "annotations": {"summary": "router-1 link down"},
                "startsAt": starts_at.isoformat(),
            }
        ]
    )
    await local_alerts.store_alerts(
        [
            {
                "labels": labels,
                "annotations": {"summary": "router-1 link up"},
                "startsAt": (starts_at + timedelta(seconds=3)).isoformat(),
                "endsAt": (starts_at + timedelta(seconds=3)).isoformat(),
            }
        ]
    )

    async with local_alert_db() as session:
        rows = list(await session.scalars(select(AlertEvent)))
    assert len(rows) == 1
    assert rows[0].status == "resolved"
    assert [event_type for event_type, _ in published] == [
        "alert_fired",
        "alert_resolved",
    ]
    assert published[0][1]["alert_id"] == str(rows[0].public_id)


async def test_local_silence_suppresses_matching_alerts(local_alert_db) -> None:
    now = datetime.now(UTC)
    silence_id = await local_alerts.create_silence(
        [{"name": "alertname", "value": "DeviceDown", "isRegex": False}],
        now - timedelta(minutes=1),
        now + timedelta(hours=1),
        created_by="operator",
        comment="maintenance",
    )

    silences = await local_alerts.list_silences()
    assert silences[0]["id"] == silence_id
    assert silences[0]["status"]["state"] == "active"
    assert local_alerts.silence_matches(
        silences[0]["matchers"], {"alertname": "DeviceDown"}
    )

    await local_alerts.store_alerts(
        [
            {
                "labels": {
                    "alertname": "DeviceDown",
                    "severity": "critical",
                    "device": "router-1",
                },
                "annotations": {"summary": "router-1 is unreachable"},
                "startsAt": now.isoformat(),
            }
        ]
    )
    async with local_alert_db() as session:
        row = await session.scalar(select(AlertEvent))
    assert row is not None
    assert row.suppressed is True

    await local_alerts.expire_silence(silence_id)
    assert (await local_alerts.list_silences())[0]["status"]["state"] == "expired"


async def test_device_down_alert_recovers_after_restart(local_alert_db) -> None:
    async with local_alert_db() as session:
        site = Site(code="LAB", name="Lab")
        session.add(site)
        await session.flush()
        device = Device(
            name="router-1",
            mgmt_ip="192.0.2.1",
            site=site,
            check_type=DeviceCheckType.PING_ONLY,
        )
        session.add(device)
        await session.commit()

    await local_alerts.record_device_status(device, is_alive=True)
    await local_alerts.record_device_status(device, is_alive=False)
    await local_alerts.record_device_status(device, is_alive=True)

    async with local_alert_db() as session:
        rows = list(await session.scalars(select(AlertEvent)))
    assert len(rows) == 1
    assert rows[0].alertname == "DeviceDown"
    assert rows[0].status == "resolved"
