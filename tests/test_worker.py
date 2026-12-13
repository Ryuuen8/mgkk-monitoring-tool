"""Unit tests for the DB-driven ping poller (uses the test database)."""

import asyncio
import math
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from app.collectors.base import CollectionResult, HealthData
from app.models import (
    CollectorType,
    CredentialProfile,
    CredentialType,
    Device,
    DeviceCheckType,
    DeviceNeighbor,
    DeviceSnapshot,
    NetworkInterface,
    Site,
)
from app.services.credentials import encrypt_secret
from app.telemetry import telemetry
from app.worker import (
    DEVICE_LATENCY_MS,
    DEVICE_UP,
    PACKET_LOSS_PERCENT,
    PING_LATENCY,
    PING_PACKET_LOSS,
    PingResult,
    _publish_device_telemetry,
    _publish_thresholds,
    configured_check,
    icmp_ping,
    list_poll_targets,
    poll_device,
    poll_due_devices,
    save_device_snapshots,
    save_interface_telemetry,
    save_neighbors,
)
from cryptography.fernet import Fernet
from sqlalchemy import select

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


async def test_icmp_ping_converts_rtt_and_loss(monkeypatch):
    import icmplib

    observed: dict[str, object] = {}

    async def fake_async_ping(
        address: str, *, count: int, timeout: float
    ) -> object:
        observed.update(address=address, count=count, timeout=timeout)
        return type(
            "PingReply",
            (),
            {"is_alive": True, "avg_rtt": 12.5, "packet_loss": 0.25},
        )()

    monkeypatch.setattr(icmplib, "async_ping", fake_async_ping)
    result = await icmp_ping("192.0.2.10", count=7, timeout=1.5)

    assert observed == {"address": "192.0.2.10", "count": 7, "timeout": 1.5}
    assert result.is_alive is True
    assert result.avg_rtt == pytest.approx(0.0125)
    assert result.packet_loss == pytest.approx(0.25)



async def test_interface_telemetry_stores_absolute_counters_and_speed(session):
    site = await make_site(session, "IT")
    device = Device(
        site_id=site.id,
        site=site,
        name="telemetry-counter-test",
        mgmt_ip="10.30.0.10",
    )
    session.add(device)
    await session.flush()
    key = (device.name, "ether1", site.code)

    await save_interface_telemetry(
        session,
        device,
        {
            1: {
                "name": "ether1",
                "description": "uplink",
                "admin": 1,
                "oper": 1,
                "speed_bps": 1_000_000_000,
                "in_octets": 100,
                "out_octets": 200,
                "in_errors": 2,
                "out_errors": 0,
                "in_discards": 0,
                "out_discards": 1,
                "crc_errors": 1,
            }
        },
    )
    row = await session.scalar(
        select(NetworkInterface).where(
            NetworkInterface.device_id == device.id,
            NetworkInterface.if_index == 1,
        )
    )
    assert row is not None
    assert row.description == "uplink"
    assert row.speed_bps == 1_000_000_000
    row.speed_override_bps = 100_000_000
    await session.commit()
    await save_interface_telemetry(
        session,
        device,
        {
            1: {
                "name": "ether1",
                "description": "uplink",
                "admin": 1,
                "oper": 1,
                "speed_bps": 1_000_000_000,
                "in_octets": 1_000_100,
                "out_octets": 240,
                "in_errors": 3,
                "out_errors": 0,
                "in_discards": 0,
                "out_discards": 1,
                "crc_errors": 4,
            }
        },
    )

    row = await session.scalar(
        select(NetworkInterface).where(
            NetworkInterface.device_id == device.id,
            NetworkInterface.if_index == 1,
        )
    )
    assert row is not None
    assert row.speed_bps == 1_000_000_000
    assert row.speed_override_bps == 100_000_000
    assert int(row.last_in_octets) == 1_000_100

    counters, gauges, _ = telemetry.snapshot()
    assert counters["interface_in_octets_total"][key] == 1_000_100
    assert counters["interface_in_crc_errors_total"][key] == 4
    assert gauges["interface_speed_bps"][key] == 100_000_000


async def test_interface_telemetry_removes_stale_series(session):
    site = await make_site(session, "ST")
    device = await make_device(session, site, "telemetry-stale-test")
    key = (device.name, "ether1", site.code)

    await save_interface_telemetry(
        session,
        device,
        {
            1: {
                "name": "ether1",
                "description": None,
                "admin": 1,
                "oper": 1,
                "speed_bps": 1000,
                "in_octets": 10,
                "out_octets": 20,
                "in_errors": 0,
                "out_errors": 0,
                "in_discards": 0,
                "out_discards": 0,
                "crc_errors": 0,
            }
        },
    )
    counters, _, _ = telemetry.snapshot()
    assert counters["interface_in_octets_total"][key] == 10

    await save_interface_telemetry(session, device, {})

    counters, gauges, _ = telemetry.snapshot()
    assert key not in counters.get("interface_in_octets_total", {})
    assert key not in gauges.get("interface_oper_status", {})
    rows = await session.scalars(
        select(NetworkInterface).where(NetworkInterface.device_id == device.id)
    )
    assert list(rows) == []


async def test_interface_telemetry_handles_agent_reindexing(session):
    site = await make_site(session, "RX")
    device = await make_device(session, site, "telemetry-reindex-test")

    await save_interface_telemetry(
        session,
        device,
        {
            64: {"name": "wireless_0", "admin": 1, "oper": 2},
            88: {"name": "wireless_16", "admin": 1, "oper": 2},
        },
    )
    # The Windows SNMP agent renumbers ifIndex values between walks; the same
    # names must keep their rows instead of colliding on (device, if_index).
    await save_interface_telemetry(
        session,
        device,
        {
            64: {"name": "ethernet_32781", "admin": 1, "oper": 1},
            98: {"name": "wireless_16", "admin": 1, "oper": 2},
        },
    )

    rows = await session.scalars(
        select(NetworkInterface).where(NetworkInterface.device_id == device.id)
    )
    assert {(row.if_index, row.name) for row in rows} == {
        (64, "ethernet_32781"),
        (88, "wireless_16"),
    }


async def test_routeros_operational_snapshots_are_upserted(session):
    site = await make_site(session, "RS")
    device = await make_device(session, site, "routeros-snapshot-test")
    await save_device_snapshots(
        session,
        device,
        {"dhcp_leases": [{"address": "192.0.2.10", "host-name": "client"}]},
    )
    await session.commit()
    await save_device_snapshots(
        session,
        device,
        {"dhcp_leases": [{"address": "192.0.2.11", "host-name": "updated"}]},
    )
    await session.commit()

    rows = await session.scalars(
        select(DeviceSnapshot).where(DeviceSnapshot.device_id == device.id)
    )
    snapshots = list(rows)
    assert len(snapshots) == 1
    assert snapshots[0].snapshot_type == "dhcp_leases"
    assert snapshots[0].payload == [
        {"address": "192.0.2.11", "host-name": "updated"}
    ]


async def test_neighbors_are_upserted_and_stale_rows_removed(session):
    from app.collectors.base import NeighborData

    site = await make_site(session, "NB")
    device = await make_device(session, site, "cisco-neighbor-test")
    await save_neighbors(
        session,
        device,
        [
            NeighborData(
                protocol="cdp",
                local_interface="Gi0/1",
                remote_device="sw2",
                remote_interface="Gi0/2",
                remote_platform="C9300",
                remote_address="192.0.2.2",
                capabilities="switch",
            ),
            NeighborData(
                protocol="lldp",
                local_interface="Gi0/2",
                remote_device="sw3",
            ),
        ],
    )
    await session.commit()

    await save_neighbors(
        session,
        device,
        [
            NeighborData(
                protocol="cdp",
                local_interface="Gi0/1",
                remote_device="sw2",
                remote_interface="Gi0/2",
                remote_platform="C9300X",
            )
        ],
    )
    await session.commit()

    rows = list(
        await session.scalars(
            select(DeviceNeighbor).where(DeviceNeighbor.device_id == device.id)
        )
    )
    assert len(rows) == 1
    assert rows[0].remote_device == "sw2"
    assert rows[0].remote_platform == "C9300X"
    assert rows[0].remote_address is None


async def make_site(session, code: str = "W") -> Site:
    site = Site(code=code, name=f"Site {code}")
    session.add(site)
    await session.flush()
    return site


async def make_device(session, site: Site, name: str, **overrides) -> Device:
    data = {
        "site_id": site.id,
        "name": name,
        "mgmt_ip": "10.30.0.1",
        "poll_interval_seconds": 60,
    }
    data.update(overrides)
    device = Device(**data)
    session.add(device)
    await session.commit()
    return device


async def test_poll_due_devices_updates_status_and_metrics(session, session_factory):
    site = await make_site(session)
    device = await make_device(session, site, "worker-rtr1")
    second = await make_device(session, site, "worker-rtr2", mgmt_ip="10.30.0.2")

    calls: list[tuple[str, int, float]] = []

    async def fake_ping(
        address: str, count: int, timeout: float
    ) -> PingResult:
        calls.append((address, count, timeout))
        return PingResult(is_alive=True, avg_rtt=0.012, packet_loss=0.25)

    last_polled: dict[int, float] = {}
    polled = await poll_due_devices(
        session_factory,
        fake_ping,
        last_polled=last_polled,
        now_monotonic=100.0,
        now=NOW,
    )

    assert polled == [device.id, second.id]
    assert sorted(calls) == [
        ("10.30.0.1", 5, 2.0),
        ("10.30.0.2", 5, 2.0),
    ]
    assert last_polled[device.id] == 100.0
    await session.refresh(device)
    assert device.last_seen_at == NOW

    labels = ("worker-rtr1", site.code, str(device.public_id))
    assert DEVICE_UP.labels(*labels)._value.get() == 1.0
    assert DEVICE_LATENCY_MS.labels(*labels)._value.get() == pytest.approx(12)
    assert PACKET_LOSS_PERCENT.labels(*labels)._value.get() == pytest.approx(
        25
    )
    assert PING_LATENCY.labels(*labels)._value.get() == pytest.approx(0.012)
    assert PING_PACKET_LOSS.labels(*labels)._value.get() == pytest.approx(0.25)


async def test_poll_due_devices_respects_each_interval(session, session_factory):
    site = await make_site(session, "I")
    device = await make_device(session, site, "worker-interval", poll_interval_seconds=60)

    async def fake_ping(
        address: str, count: int, timeout: float
    ) -> PingResult:
        return PingResult(is_alive=True, avg_rtt=0.001, packet_loss=0.0)

    last_polled = {device.id: 100.0}

    # 30 seconds later: not due yet.
    assert (
        await poll_due_devices(
            session_factory,
            fake_ping,
            last_polled=last_polled,
            now_monotonic=130.0,
        )
        == []
    )

    # 60 seconds later: due again.
    assert await poll_due_devices(
        session_factory, fake_ping, last_polled=last_polled, now_monotonic=160.0
    ) == [device.id]
    assert last_polled[device.id] == 160.0


async def test_poll_due_devices_uses_per_device_ping_settings(
    session, session_factory
):
    site = await make_site(session, "P")
    device = await make_device(
        session,
        site,
        "worker-settings",
        ping_count=8,
        ping_timeout_seconds=1.25,
    )

    seen: list[tuple[str, int, float]] = []

    async def fake_ping(
        address: str, count: int, timeout: float
    ) -> PingResult:
        seen.append((address, count, timeout))
        return PingResult(is_alive=True, avg_rtt=0.01, packet_loss=0.0)

    assert await poll_due_devices(
        session_factory, fake_ping, now_monotonic=1.0
    ) == [device.id]
    assert seen == [("10.30.0.1", 8, 1.25)]


async def test_dead_device_does_not_delay_other_devices(
    session, session_factory
):
    site = await make_site(session, "C")
    slow = await make_device(
        session, site, "worker-slow", mgmt_ip="10.30.0.10"
    )
    fast = await make_device(
        session, site, "worker-fast", mgmt_ip="10.30.0.11"
    )

    slow_started = asyncio.Event()
    release_slow = asyncio.Event()

    async def fake_ping(
        address: str, count: int, timeout: float
    ) -> PingResult:
        if address == "10.30.0.10":
            slow_started.set()
            await release_slow.wait()
            return PingResult(
                is_alive=False, avg_rtt=float("nan"), packet_loss=1.0
            )
        return PingResult(is_alive=True, avg_rtt=0.005, packet_loss=0.0)

    cycle = asyncio.create_task(
        poll_due_devices(session_factory, fake_ping, now_monotonic=1.0)
    )
    try:
        await asyncio.wait_for(slow_started.wait(), timeout=5)

        # The fast device must be published while the slow one is blocked.
        labels = ("worker-fast", site.code, str(fast.public_id))
        for _ in range(200):
            if DEVICE_UP.labels(*labels)._value.get() == 1.0:
                break
            await asyncio.sleep(0.01)
        assert DEVICE_UP.labels(*labels)._value.get() == 1.0
        assert not cycle.done()
    finally:
        release_slow.set()

    assert await asyncio.wait_for(cycle, timeout=5) == [slow.id, fast.id]


async def test_failed_ping_marks_device_down_without_timestamp(
    session, session_factory
):
    site = await make_site(session, "D")
    device = await make_device(session, site, "worker-down")

    async def fake_ping(
        address: str, count: int, timeout: float
    ) -> PingResult:
        return PingResult(
            is_alive=False, avg_rtt=float("nan"), packet_loss=1.0
        )

    assert await poll_due_devices(
        session_factory, fake_ping, last_polled={}, now_monotonic=10.0
    ) == [device.id]

    labels = ("worker-down", site.code, str(device.public_id))
    assert DEVICE_UP.labels(*labels)._value.get() == 0.0
    assert PACKET_LOSS_PERCENT.labels(*labels)._value.get() == 100
    assert math.isnan(PING_LATENCY.labels(*labels)._value.get())
    assert PING_PACKET_LOSS.labels(*labels)._value.get() == 1.0
    await session.refresh(device)
    assert device.last_seen_at is None


async def test_poll_due_devices_respects_concurrency_limit(
    session, session_factory
):
    site = await make_site(session, "K")
    for index in range(3):
        await make_device(
            session, site, f"worker-limit-{index}", mgmt_ip=f"10.30.1.{index}"
        )

    active = 0
    peak = 0

    async def fake_ping(
        address: str, count: int, timeout: float
    ) -> PingResult:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        return PingResult(is_alive=True, avg_rtt=0.001, packet_loss=0.0)

    await poll_due_devices(
        session_factory, fake_ping, now_monotonic=1.0, max_concurrency=1
    )

    assert peak == 1


async def test_collect_telemetry_uses_profile_snmp_settings(monkeypatch):
    from app import worker
    from app.collectors.base import SystemInfo
    from app.collectors.generic_snmp import collector as generic_snmp
    from app.collectors.profile_engine import ProfileResult

    captured: dict[str, object] = {}

    class FakeEngine:
        def close_dispatcher(self):
            return None

    async def fake_open(device, *, timeout, retries):
        captured.update(timeout=timeout, retries=retries)
        return FakeEngine(), object(), object()

    async def fake_poll(engine, auth, target, profile, *, device_name):
        captured["profile"] = profile.name
        return ProfileResult(system=SystemInfo(name="lab"))

    monkeypatch.setattr(generic_snmp, "open_target", fake_open)
    monkeypatch.setattr(worker, "poll_profile", fake_poll)
    device = type(
        "DeviceStub",
        (),
        {
            "name": "worker-snmp-settings",
            "profile": "generic-snmp",
            "collector": CollectorType.GENERIC,
            "check_type": DeviceCheckType.SNMP,
            "credential_profile": type(
                "CredentialStub", (), {"credential_type": CredentialType.SNMP_V2C}
            )(),
            "ssh_credential_profile": None,
        },
    )()

    result = await worker.collect_telemetry(device)

    assert captured == {"timeout": 2.0, "retries": 1, "profile": "generic-snmp"}
    assert result.system.name == "lab"


async def test_profile_declared_collector_runs_only_that_plugin(monkeypatch):
    from app import worker
    from app.collectors.base import SystemInfo

    calls: list[str] = []

    class FakeCollector:
        async def collect(self, device):
            calls.append(device.name)
            return CollectionResult(system=SystemInfo(name="plugin"))

    def fake_get_collector(name):
        assert name == "profile-plugin"
        return FakeCollector()

    monkeypatch.setattr(
        worker,
        "_device_profile",
        lambda device: SimpleNamespace(collector="profile-plugin"),
    )
    monkeypatch.setattr(worker, "get_collector", fake_get_collector)
    device = SimpleNamespace(
        name="plugin-device",
        collector=CollectorType.GENERIC,
        check_type=DeviceCheckType.PING_ONLY,
        credential_profile=None,
    )

    result = await worker.collect_telemetry(device)

    assert calls == ["plugin-device"]
    assert result.system.name == "plugin"


def test_device_telemetry_removes_unavailable_health_gauges():
    device = SimpleNamespace(name="stale-health", site=SimpleNamespace(code="LAB"))
    _publish_device_telemetry(
        device,
        CollectionResult(
            health=HealthData(cpu_usage_percent=32, memory_used_bytes=400)
        ),
    )
    _publish_device_telemetry(
        device,
        CollectionResult(health=HealthData(memory_used_bytes=450)),
    )

    _, _, gauges = telemetry.snapshot()
    assert gauges["device_cpu_usage_percent"] == {}
    assert gauges["device_memory_used_bytes"][(device.name, "LAB")] == 450
    telemetry.remove_device(device.name, "LAB")


async def test_snmp_telemetry_failure_publishes_snmp_up_zero(session, monkeypatch):
    from app import worker
    from app.telemetry import telemetry

    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    site = await make_site(session, "SU")
    profile = CredentialProfile(
        name="snmp-worker-profile",
        credential_type=CredentialType.SNMP_V2C,
        secret_ciphertext=encrypt_secret("public"),
        port=161,
    )
    session.add(profile)
    await session.flush()
    await make_device(
        session,
        site,
        "worker-snmp-failure",
        check_type="snmp",
        credential_profile_id=profile.id,
    )
    device = (await list_poll_targets(session))[0]

    async def fake_snmp_check(address, port, community, *, timeout=2.0):
        return PingResult(is_alive=True, avg_rtt=0.01, packet_loss=0.0)

    async def fake_collect(device):
        raise OSError("SNMP walk failed")

    monkeypatch.setattr(worker, "snmp_check", fake_snmp_check)
    monkeypatch.setattr(worker, "collect_telemetry", fake_collect)
    telemetry.set_device_gauge(
        "device_cpu_usage_percent", device.name, site.code, 44
    )
    telemetry.set_device_gauge(
        "device_memory_used_bytes", device.name, site.code, 900
    )

    result = await poll_device(session, device)

    assert result.is_alive is True
    _, _, device_gauges = telemetry.snapshot()
    assert device_gauges["snmp_up"][(device.name, site.code)] == 0
    assert device_gauges["device_cpu_usage_percent"] == {}
    assert device_gauges["device_memory_used_bytes"] == {}
    telemetry.remove_device(device.name, site.code)


async def test_pinger_exception_marks_device_down(session):
    site = await make_site(session, "E")
    await make_device(session, site, "worker-error")
    device = (await list_poll_targets(session))[0]

    async def boom(address: str, count: int, timeout: float) -> PingResult:
        raise OSError("network unreachable")

    result = await poll_device(session, device, boom)

    assert result.is_alive is False
    assert result.packet_loss == 1.0
    assert (
        DEVICE_UP.labels(
            "worker-error", site.code, str(device.public_id)
        )._value.get()
        == 0.0
    )


async def test_list_poll_targets_skips_inactive_devices(session):
    site = await make_site(session, "F")
    await make_device(session, site, "worker-active")
    await make_device(session, site, "worker-paused", is_active=False)
    profile = CredentialProfile(
        name="worker-snmp-profile",
        credential_type=CredentialType.SNMP_V2C,
        secret_ciphertext="encrypted",
        port=161,
    )
    session.add(profile)
    await session.commit()
    await make_device(
        session,
        site,
        "worker-snmp",
        check_type="snmp",
        credential_profile_id=profile.id,
    )

    targets = await list_poll_targets(session)

    assert [device.name for device in targets] == [
        "worker-active",
        "worker-snmp",
    ]
    assert targets[0].site.code == "F"
    assert targets[1].credential_profile.name == "worker-snmp-profile"


async def test_configured_snmp_check_decrypts_profile_secret(
    session, monkeypatch
):
    from app import worker

    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    site = await make_site(session, "S")
    profile = CredentialProfile(
        name="snmp-check-profile",
        credential_type=CredentialType.SNMP_V2C,
        secret_ciphertext=encrypt_secret("private-community"),
        port=1161,
    )
    device = Device(
        site_id=site.id,
        name="snmp-check-device",
        mgmt_ip="192.0.2.5",
        check_type="snmp",
        credential_profile=profile,
    )
    session.add(device)
    await session.flush()

    calls = []

    async def fake_snmp(address, port, community, *, timeout=2.0):
        calls.append((address, port, community, timeout))
        return PingResult(is_alive=True, avg_rtt=0.01, packet_loss=0.0)

    monkeypatch.setattr(worker, "snmp_check", fake_snmp)
    result = await configured_check(device)
    assert result.is_alive
    assert calls == [("192.0.2.5", 1161, "private-community", 2.0)]


async def test_configured_restconf_check_uses_cisco_probe(monkeypatch):
    from app import worker
    from app.collectors.cisco import restconf

    calls = []

    async def fake_probe(device):
        calls.append(device.name)
        return 0.02

    monkeypatch.setattr(restconf, "probe_restconf", fake_probe)
    monkeypatch.setattr(worker, "decrypt_secret", lambda _value: "unused")
    device = Device(
        site_id=1,
        name="cisco-restconf-check",
        mgmt_ip="192.0.2.6",
        check_type="restconf",
        credential_profile=CredentialProfile(
            name="cisco-restconf-profile",
            credential_type=CredentialType.CISCO_RESTCONF,
            username="monitor",
            secret_ciphertext="unused",
        ),
    )

    result = await configured_check(device)
    assert result.is_alive
    assert result.avg_rtt == 0.02
    assert calls == ["cisco-restconf-check"]


async def test_routeros_api_check_uses_https_and_profile_options(monkeypatch):
    from app import worker
    from app.collectors.mikrotik import collector as mikrotik

    calls = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, *, verify, timeout):
            calls["verify"] = verify
            calls["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return None

        async def get(self, url, *, auth):
            calls["url"] = url
            calls["auth"] = auth
            return FakeResponse()

    monkeypatch.setattr(mikrotik.httpx, "AsyncClient", FakeClient)
    result = await worker.routeros_api_check(
        "2001:db8::1",
        8443,
        "monitor",
        "router-password",
        verify_tls=False,
    )

    assert result.is_alive
    assert calls == {
        "verify": False,
        "timeout": 5.0,
        "url": "https://[2001:db8::1]:8443/rest/system/resource",
        "auth": ("monitor", "router-password"),
    }


def test_publish_thresholds_exports_profile_defaults():
    device = type(
        "DeviceStub",
        (),
        {
            "id": 9001,
            "name": "threshold-device",
            "profile": "generic-snmp",
            "collector": CollectorType.GENERIC,
            "site": type("SiteStub", (), {"code": "HQ"})(),
        },
    )()

    _publish_thresholds(device)
    _, _, device_gauges = telemetry.snapshot()

    assert device_gauges["device_threshold_latency_ms"][("threshold-device", "HQ")] == 150
    assert (
        device_gauges["device_threshold_packet_loss_percent"][
            ("threshold-device", "HQ")
        ]
        == 5
    )
    assert (
        device_gauges["device_threshold_temperature_celsius"][
            ("threshold-device", "HQ")
        ]
        == 70
    )
    assert (
        device_gauges["device_threshold_utilization_ratio"][
            ("threshold-device", "HQ")
        ]
        == 0.8
    )


def test_publish_device_telemetry_exports_and_clears_stack_master():
    device = type(
        "DeviceStub",
        (),
        {
            "id": 9002,
            "name": "stack-device",
            "site": type("SiteStub", (), {"code": "HQ"})(),
        },
    )()

    _publish_device_telemetry(
        device,
        CollectionResult(
            snapshots={
                "stack_members": [
                    {"member": 1, "role": "master"},
                    {"member": 2, "role": "member"},
                ]
            }
        ),
    )
    _, _, device_gauges = telemetry.snapshot()
    assert device_gauges["device_stack_master_id"][("stack-device", "HQ")] == 1

    _publish_device_telemetry(device, CollectionResult())
    _, _, device_gauges = telemetry.snapshot()
    assert ("stack-device", "HQ") not in device_gauges.get(
        "device_stack_master_id", {}
    )
