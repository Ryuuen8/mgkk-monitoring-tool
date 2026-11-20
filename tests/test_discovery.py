"""Discovery safety, run execution, and candidate deduplication tests."""

from datetime import UTC, datetime, timedelta

import pytest
from app.collectors.generic_snmp import DeviceIdentity
from app.models import (
    CredentialProfile,
    CredentialType,
    Device,
    DiscoveryCandidate,
    DiscoveryRun,
    DiscoverySubnet,
    DiscoverySubnetCredential,
    Site,
)
from app.profiles import DEFAULT_PROFILES_DIR, load_profile_files
from app.profiles.detection import DetectionResult
from app.services.credentials import encrypt_secret
from app.services.discovery import (
    DiscoveryError,
    TokenBucket,
    claim_next_run,
    enqueue_due_runs,
    execute_run,
    parse_discovery_cidr,
    recover_interrupted_runs,
    store_candidate,
)
from sqlalchemy import func, select


def _registry():
    return load_profile_files(DEFAULT_PROFILES_DIR)


async def _setup_subnet(session, code: str = "D"):
    site = Site(code=code, name=f"Discovery {code}")
    session.add(site)
    await session.flush()
    credential = CredentialProfile(
        name=f"discovery-{code}",
        credential_type=CredentialType.SNMP_V2C,
        secret_ciphertext=encrypt_secret("public"),
        port=161,
    )
    session.add(credential)
    await session.flush()
    subnet = DiscoverySubnet(
        site_id=site.id,
        cidr="192.168.50.0/30",
        ping_rate_pps=50,
        snmp_rate_pps=50,
        ping_timeout_ms=100,
        snmp_timeout_seconds=0.2,
        scan_interval_seconds=60,
    )
    session.add(subnet)
    await session.flush()
    session.add(
        DiscoverySubnetCredential(
            subnet_id=subnet.id,
            credential_profile_id=credential.id,
            priority=0,
        )
    )
    run = DiscoveryRun(
        subnet_id=subnet.id,
        site_id=site.id,
        cidr=subnet.cidr,
        status="queued",
    )
    session.add(run)
    await session.commit()
    return site, credential, subnet, run


async def test_discovery_cidr_guardrails():
    assert str(parse_discovery_cidr("192.168.50.0/30")) == "192.168.50.0/30"
    assert str(parse_discovery_cidr("127.0.0.1/32")) == "127.0.0.1/32"

    with pytest.raises(DiscoveryError, match="private"):
        parse_discovery_cidr("8.8.8.0/30")
    with pytest.raises(DiscoveryError, match="IPv4"):
        parse_discovery_cidr("2001:db8::/126")
    with pytest.raises(DiscoveryError, match="limit"):
        parse_discovery_cidr("192.168.0.0/16", max_hosts=100)


async def test_token_bucket_serializes_requests():
    bucket = TokenBucket(1000)
    await bucket.acquire()
    await bucket.acquire()


async def test_execute_run_detects_and_queues_candidate(session, session_factory):
    _site, credential, _subnet, run = await _setup_subnet(session)

    async def fake_ping(address: str, timeout: float) -> bool:
        return address.endswith(".1")

    async def fake_identity(
        address: str, profile: CredentialProfile, *, timeout: float = 2.0
    ) -> DeviceIdentity:
        assert profile.id == credential.id
        return DeviceIdentity(
            sys_name="lab-sw",
            sys_descr="Cisco IOS XE Software, Version 17.9",
            sys_object_id="1.3.6.1.4.1.9.1.2494",
            mac="aa:bb:cc:dd:ee:01",
            model="C9300-48P",
            serial_number="FOC1234",
            software_revision="17.9.4",
            entity_description="Cisco Catalyst 9300",
        )

    await execute_run(
        session_factory,
        run.id,
        pinger=fake_ping,
        identity_probe=fake_identity,
        registry=_registry(),
    )

    await session.refresh(run)
    assert run.status == "completed"
    assert run.total_hosts == 2
    assert run.responsive_hosts == 1
    assert run.snmp_hosts == 1
    assert run.candidate_count == 1

    candidate = await session.scalar(select(DiscoveryCandidate))
    assert candidate is not None
    assert str(candidate.ip_address) == "192.168.50.1"
    assert candidate.mac == "aa:bb:cc:dd:ee:01"
    assert candidate.detected_profile == "cisco-iosxe"
    assert candidate.profile_matched is True
    assert candidate.state == "pending"
    assert candidate.vendor == "Cisco"
    assert candidate.os_family == "iosxe"
    assert candidate.os_version == "17.9.4"
    assert candidate.model == "C9300-48P"
    assert candidate.credential_profile_id == credential.id


async def test_unknown_identity_goes_to_needs_profile(session, session_factory):
    _site, _credential, _subnet, run = await _setup_subnet(session, "E")

    async def fake_ping(address: str, timeout: float) -> bool:
        return True

    async def fake_identity(
        address: str, profile: CredentialProfile, *, timeout: float = 2.0
    ) -> DeviceIdentity:
        return DeviceIdentity(
            sys_name="mystery",
            sys_descr="Unknown appliance",
            sys_object_id="1.3.6.1.4.1.55555.1",
            mac="aa:bb:cc:dd:ee:02",
        )

    await execute_run(
        session_factory,
        run.id,
        pinger=fake_ping,
        identity_probe=fake_identity,
        registry=_registry(),
    )

    candidate = await session.scalar(select(DiscoveryCandidate))
    assert candidate is not None
    assert candidate.state == "needs_profile"
    assert candidate.profile_matched is False
    assert candidate.detected_profile == "generic-snmp"


async def test_candidate_mac_match_marks_duplicate(session, session_factory):
    site, _credential, _subnet, run = await _setup_subnet(session, "F")
    existing = Device(
        site_id=site.id,
        name="already-monitored",
        mgmt_ip="192.168.50.1",
        mac="aa:bb:cc:dd:ee:03",
    )
    session.add(existing)
    await session.commit()

    async def fake_ping(address: str, timeout: float) -> bool:
        return address.endswith(".1")

    async def fake_identity(
        address: str, profile: CredentialProfile, *, timeout: float = 2.0
    ) -> DeviceIdentity:
        return DeviceIdentity(
            sys_name="already-monitored",
            sys_descr="Cisco IOS XE Software",
            sys_object_id="1.3.6.1.4.1.9.1.2494",
            mac="aa:bb:cc:dd:ee:03",
        )

    await execute_run(
        session_factory,
        run.id,
        pinger=fake_ping,
        identity_probe=fake_identity,
        registry=_registry(),
    )

    candidate = await session.scalar(select(DiscoveryCandidate))
    assert candidate is not None
    assert candidate.state == "duplicate"
    assert candidate.device_id == existing.id
    assert await session.scalar(select(func.count(Device.id))) == 1


async def test_repeated_discovery_updates_same_candidate(
    session, session_factory
):
    _site, _credential, subnet, first_run = await _setup_subnet(session, "G")

    async def fake_ping(address: str, timeout: float) -> bool:
        return address.endswith(".1")

    async def fake_identity(
        address: str, profile: CredentialProfile, *, timeout: float = 2.0
    ) -> DeviceIdentity:
        return DeviceIdentity(
            sys_name="lab-sw",
            sys_descr="Cisco IOS XE Software",
            sys_object_id="1.3.6.1.4.1.9.1.2494",
            mac="aa:bb:cc:dd:ee:04",
        )

    await execute_run(
        session_factory,
        first_run.id,
        pinger=fake_ping,
        identity_probe=fake_identity,
        registry=_registry(),
    )
    second_run = DiscoveryRun(
        subnet_id=subnet.id,
        site_id=first_run.site_id,
        cidr=first_run.cidr,
        status="queued",
    )
    session.add(second_run)
    await session.commit()
    await execute_run(
        session_factory,
        second_run.id,
        pinger=fake_ping,
        identity_probe=fake_identity,
        registry=_registry(),
    )

    count = await session.scalar(select(func.count(DiscoveryCandidate.id)))
    candidate = await session.scalar(select(DiscoveryCandidate))
    assert count == 1
    assert candidate is not None
    assert candidate.last_run_id == second_run.id


async def test_claim_and_recover_runs(session, session_factory):
    _site, _credential, _subnet, run = await _setup_subnet(session, "H")

    claimed = await claim_next_run(session_factory)
    assert claimed == run.id
    assert await claim_next_run(session_factory) is None

    await session.refresh(run)
    assert run.status == "running"

    recovered = await recover_interrupted_runs(session_factory)
    assert recovered == 1
    await session.refresh(run)
    assert run.status == "failed"
    assert "restarted" in (run.error or "")


async def test_enqueue_due_runs_creates_one_active_run(session, session_factory):
    _site, _credential, subnet, run = await _setup_subnet(session, "I")
    old = datetime.now(UTC) - timedelta(seconds=120)
    run.status = "completed"
    run.created_at = old
    run.finished_at = old
    await session.commit()

    created = await enqueue_due_runs(session_factory)
    assert len(created) == 1
    assert await enqueue_due_runs(session_factory) == []

    queued = await session.scalar(
        select(DiscoveryRun).where(DiscoveryRun.status == "queued")
    )
    assert queued is not None
    assert queued.subnet_id == subnet.id


async def test_store_candidate_keeps_approved_state(session):
    site, _credential, _subnet, run = await _setup_subnet(session, "J")
    candidate = DiscoveryCandidate(
        site_id=site.id,
        ip_address="192.168.50.1",
        mac="aa:bb:cc:dd:ee:05",
        state="approved",
        detected_profile="generic-snmp",
    )
    session.add(candidate)
    await session.commit()

    await store_candidate(
        session,
        run=run,
        address="192.168.50.1",
        identity=DeviceIdentity(
            sys_name="approved",
            sys_descr="Cisco IOS XE Software",
            sys_object_id="1.3.6.1.4.1.9.1.2494",
            mac="aa:bb:cc:dd:ee:05",
        ),
        detected=DetectionResult(
            profile="cisco-iosxe",
            basic_metrics_only=False,
            matched=True,
            vendor="Cisco",
            os_family="iosxe",
        ),
        credential_profile_id=None,
    )
    await session.commit()

    rows = (await session.scalars(select(DiscoveryCandidate))).all()
    assert len(rows) == 1
    assert rows[0].state == "approved"
    assert rows[0].detected_profile == "cisco-iosxe"
