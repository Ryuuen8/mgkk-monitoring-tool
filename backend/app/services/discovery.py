"""Rate-limited subnet discovery and the candidate review queue."""

import asyncio
import ipaddress
import logging
import os
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.collectors.generic_snmp import DeviceIdentity, probe_identity_details
from app.models import (
    CredentialProfile,
    CredentialType,
    Device,
    DiscoveryCandidate,
    DiscoveryRun,
    DiscoverySubnet,
)
from app.profiles import ProfileRegistry, get_registry
from app.profiles.detection import DetectionResult, match_profile

logger = logging.getLogger(__name__)

PingProbe = Callable[[str, float], Awaitable[bool]]
IdentityProbe = Callable[..., Awaitable[DeviceIdentity]]


class DiscoveryError(RuntimeError):
    """A discovery request is unsafe or cannot be executed."""


@dataclass(frozen=True)
class ScanSettings:
    ping_rate_pps: int
    snmp_rate_pps: int
    ping_timeout_seconds: float
    snmp_timeout_seconds: float
    concurrency: int


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return default
    return max(minimum, value)


def discovery_max_hosts() -> int:
    return _env_int("DISCOVERY_MAX_HOSTS", 1024)


def discovery_concurrency() -> int:
    return _env_int("DISCOVERY_CONCURRENCY", 24)


def parse_discovery_cidr(
    cidr: str, *, max_hosts: int | None = None
) -> ipaddress.IPv4Network:
    """Accept only private, link-local, or loopback IPv4 ranges.

    This is a guardrail against accidentally sweeping a production network.
    """
    try:
        network = ipaddress.ip_network(cidr, strict=False)
    except ValueError as exc:
        raise DiscoveryError(f"invalid CIDR: {exc}") from None
    if network.version != 4:
        raise DiscoveryError("discovery supports IPv4 CIDRs only")
    if not (
        network.is_private
        or network.is_link_local
        or network.is_loopback
    ):
        raise DiscoveryError(
            "discovery is limited to private, link-local, or loopback IPv4 ranges"
        )
    if network.is_multicast or network.is_reserved:
        raise DiscoveryError("discovery does not scan multicast or reserved ranges")
    limit = discovery_max_hosts() if max_hosts is None else max_hosts
    host_count = _host_count(network)
    if host_count > limit:
        raise DiscoveryError(
            f"CIDR has {host_count} hosts; the limit is {limit}"
        )
    return network


def _host_count(network: ipaddress.IPv4Network) -> int:
    if network.prefixlen >= 31:
        return network.num_addresses
    return max(0, network.num_addresses - 2)


def _hosts(network: ipaddress.IPv4Network) -> list[str]:
    if network.prefixlen >= 31:
        return [str(address) for address in network]
    return [str(address) for address in network.hosts()]


class TokenBucket:
    """Small async token bucket; no extra dependency or background task."""

    def __init__(self, rate_per_second: int) -> None:
        self.rate = max(1, rate_per_second)
        self._tokens = float(self.rate)
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = now - self._updated
                self._tokens = min(
                    float(self.rate), self._tokens + elapsed * self.rate
                )
                self._updated = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                await asyncio.sleep((1.0 - self._tokens) / self.rate)


async def _icmp_probe(address: str, timeout: float) -> bool:
    from icmplib import async_ping

    result = await async_ping(address, count=1, timeout=timeout)
    return bool(result.is_alive)


def _settings(subnet: DiscoverySubnet | None) -> ScanSettings:
    if subnet is not None:
        return ScanSettings(
            ping_rate_pps=subnet.ping_rate_pps,
            snmp_rate_pps=subnet.snmp_rate_pps,
            ping_timeout_seconds=subnet.ping_timeout_ms / 1000.0,
            snmp_timeout_seconds=subnet.snmp_timeout_seconds,
            concurrency=discovery_concurrency(),
        )
    return ScanSettings(
        ping_rate_pps=_env_int("DISCOVERY_PING_RATE_PPS", 50),
        snmp_rate_pps=_env_int("DISCOVERY_SNMP_RATE_PPS", 10),
        ping_timeout_seconds=float(
            os.getenv("DISCOVERY_PING_TIMEOUT_SECONDS", "1")
        ),
        snmp_timeout_seconds=float(
            os.getenv("DISCOVERY_SNMP_TIMEOUT_SECONDS", "2")
        ),
        concurrency=discovery_concurrency(),
    )


def _snmp_credentials(subnet: DiscoverySubnet | None) -> list[CredentialProfile]:
    if subnet is None:
        return []
    profiles = [
        entry.credential_profile
        for entry in subnet.credentials
        if entry.credential_profile is not None
        and entry.credential_profile.credential_type
        in {CredentialType.SNMP_V2C, CredentialType.SNMP_V3}
    ]
    return profiles


async def _set_run(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: int,
    **values: object,
) -> None:
    async with session_factory() as session:
        run = await session.get(DiscoveryRun, run_id)
        if run is None:
            return
        for key, value in values.items():
            setattr(run, key, value)
        await session.commit()


async def _refresh_progress(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: int,
    *,
    responsive: int,
    snmp: int,
    candidates: int,
) -> None:
    await _set_run(
        session_factory,
        run_id,
        responsive_hosts=responsive,
        snmp_hosts=snmp,
        candidate_count=candidates,
    )


async def _is_cancelled(
    session_factory: async_sessionmaker[AsyncSession], run_id: int
) -> bool:
    async with session_factory() as session:
        status = await session.scalar(
            select(DiscoveryRun.status).where(DiscoveryRun.id == run_id)
        )
    return status == "cancelled"


async def claim_next_run(
    session_factory: async_sessionmaker[AsyncSession],
) -> int | None:
    """Claim one queued run with SKIP LOCKED so restarts do not double-run it."""
    async with session_factory() as session:
        run = await session.scalar(
            select(DiscoveryRun)
            .where(DiscoveryRun.status == "queued")
            .order_by(DiscoveryRun.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if run is None:
            return None
        run.status = "running"
        run.started_at = datetime.now(UTC)
        await session.commit()
        return run.id


async def recover_interrupted_runs(
    session_factory: async_sessionmaker[AsyncSession],
) -> int:
    """Fail runs left running by a stopped worker; never auto-resume a sweep."""
    async with session_factory() as session:
        runs = (
            await session.scalars(
                select(DiscoveryRun).where(DiscoveryRun.status == "running")
            )
        ).all()
        for run in runs:
            run.status = "failed"
            run.error = "worker restarted during the scan"
            run.finished_at = datetime.now(UTC)
        await session.commit()
        return len(runs)


async def enqueue_due_runs(
    session_factory: async_sessionmaker[AsyncSession],
) -> list[int]:
    """Queue scheduled scans whose interval elapsed and whose subnet is idle."""
    async with session_factory() as session:
        subnets = (
            await session.scalars(
                select(DiscoverySubnet).where(DiscoverySubnet.enabled.is_(True))
            )
        ).all()
        created: list[int] = []
        now = datetime.now(UTC)
        for subnet in subnets:
            last_run = await session.scalar(
                select(DiscoveryRun)
                .where(DiscoveryRun.subnet_id == subnet.id)
                .order_by(DiscoveryRun.created_at.desc())
                .limit(1)
            )
            if last_run is not None and last_run.status in {"queued", "running"}:
                continue
            reference = (
                last_run.finished_at or last_run.created_at
                if last_run is not None
                else None
            )
            if (
                reference is not None
                and reference.tzinfo is not None
                and (now - reference).total_seconds()
                < subnet.scan_interval_seconds
            ):
                continue
            run = DiscoveryRun(
                subnet_id=subnet.id,
                site_id=subnet.site_id,
                cidr=subnet.cidr,
                status="queued",
                requested_by="scheduler",
            )
            session.add(run)
            await session.flush()
            created.append(run.id)
        await session.commit()
        return created


async def _find_existing_device(
    session: AsyncSession, site_id: int, identity: DeviceIdentity, address: str
) -> Device | None:
    if identity.mac:
        device = await session.scalar(
            select(Device).where(Device.mac == identity.mac).limit(1)
        )
        if device is not None:
            return device
    return await session.scalar(
        select(Device)
        .where(Device.site_id == site_id, Device.mgmt_ip == address)
        .limit(1)
    )


async def store_candidate(
    session: AsyncSession,
    *,
    run: DiscoveryRun,
    address: str,
    identity: DeviceIdentity,
    detected: DetectionResult,
    credential_profile_id: int | None,
) -> DiscoveryCandidate:
    """Upsert one candidate using MAC first, then IP.

    Existing ignored/approved rows keep their review state; a new observation
    only refreshes identity and last_seen.
    """
    by_mac = None
    if identity.mac:
        by_mac = await session.scalar(
            select(DiscoveryCandidate)
            .where(
                DiscoveryCandidate.site_id == run.site_id,
                DiscoveryCandidate.mac == identity.mac,
            )
            .limit(1)
        )
    by_ip = await session.scalar(
        select(DiscoveryCandidate)
        .where(
            DiscoveryCandidate.site_id == run.site_id,
            DiscoveryCandidate.ip_address == address,
        )
        .limit(1)
    )
    candidate = by_mac or by_ip
    existing = await _find_existing_device(
        session, run.site_id, identity, address
    )
    inferred_state = (
        "duplicate"
        if existing is not None
        else ("needs_profile" if not detected.matched else "pending")
    )
    if candidate is None:
        candidate = DiscoveryCandidate(
            site_id=run.site_id,
            ip_address=address,
            state=inferred_state,
            first_seen_at=datetime.now(UTC),
        )
        session.add(candidate)
    elif candidate.state not in {"approved", "ignored"}:
        candidate.state = inferred_state
        if candidate is by_mac and by_ip is None:
            candidate.ip_address = address

    candidate.mac = identity.mac
    candidate.sys_name = identity.sys_name
    candidate.sys_descr = identity.sys_descr
    candidate.sys_object_id = identity.sys_object_id
    candidate.vendor = detected.vendor
    candidate.model = identity.model
    candidate.serial_number = identity.serial_number
    candidate.os_family = detected.os_family
    candidate.os_version = identity.software_revision
    candidate.device_type = detected.device_type
    candidate.detected_profile = detected.profile
    candidate.profile_matched = detected.matched
    candidate.credential_profile_id = credential_profile_id
    candidate.last_run_id = run.id
    candidate.last_seen_at = datetime.now(UTC)
    if existing is not None:
        candidate.device_id = existing.id
        if candidate.state != "approved":
            candidate.state = "duplicate"
    await session.flush()
    return candidate


async def _probe_and_store(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    run: DiscoveryRun,
    address: str,
    credentials: list[CredentialProfile],
    settings: ScanSettings,
    registry: ProfileRegistry,
    snmp_bucket: TokenBucket,
    identity_probe: IdentityProbe,
) -> tuple[bool, bool, int]:
    for credential in credentials:
        await snmp_bucket.acquire()
        try:
            identity = await identity_probe(
                address, credential, timeout=settings.snmp_timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001 - try the next credential
            logger.debug(
                "Discovery SNMP identity failed for %s with %s: %s",
                address,
                credential.name,
                type(exc).__name__,
            )
            continue
        detected = match_profile(
            registry,
            identity.sys_object_id,
            identity.sys_descr,
            identity.entity_model,
        )
        async with session_factory() as session:
            persistent_run = await session.get(DiscoveryRun, run.id)
            if persistent_run is None:
                return True, True, 0
            await store_candidate(
                session,
                run=persistent_run,
                address=address,
                identity=identity,
                detected=detected,
                credential_profile_id=credential.id,
            )
            await session.commit()
        return True, True, 1
    return True, False, 0


async def execute_run(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: int,
    *,
    pinger: PingProbe = _icmp_probe,
    identity_probe: IdentityProbe = probe_identity_details,
    registry: ProfileRegistry | None = None,
) -> None:
    """Execute one queued/running scan. Failures are recorded on the run."""
    active_registry = registry or get_registry()
    async with session_factory() as session:
        run = await session.get(DiscoveryRun, run_id)
        if run is None:
            return
        subnet = (
            await session.get(DiscoverySubnet, run.subnet_id)
            if run.subnet_id is not None
            else None
        )
        if subnet is not None:
            await session.refresh(subnet, attribute_names=["credentials"])
            for entry in subnet.credentials:
                await session.refresh(entry, attribute_names=["credential_profile"])
        credentials = _snmp_credentials(subnet)
        settings = _settings(subnet)
        cidr = str(run.cidr)

    try:
        network = parse_discovery_cidr(cidr)
    except DiscoveryError as exc:
        await _set_run(
            session_factory,
            run_id,
            status="failed",
            error=str(exc),
            finished_at=datetime.now(UTC),
        )
        return
    hosts = _hosts(network)
    await _set_run(
        session_factory,
        run_id,
        status="running",
        started_at=datetime.now(UTC),
        total_hosts=len(hosts),
        responsive_hosts=0,
        snmp_hosts=0,
        candidate_count=0,
        error=None,
    )
    if not credentials:
        await _set_run(
            session_factory,
            run_id,
            status="failed",
            error="no SNMP v2c/v3 credentials configured",
            finished_at=datetime.now(UTC),
        )
        return

    ping_bucket = TokenBucket(settings.ping_rate_pps)
    snmp_bucket = TokenBucket(settings.snmp_rate_pps)
    semaphore = asyncio.Semaphore(settings.concurrency)
    counters = {"responsive": 0, "snmp": 0, "candidates": 0}
    lock = asyncio.Lock()

    async with session_factory() as session:
        persistent_run = await session.get(DiscoveryRun, run_id)
        if persistent_run is None:
            return

    async def scan_one(address: str) -> None:
        async with semaphore:
            await ping_bucket.acquire()
            try:
                alive = await pinger(address, settings.ping_timeout_seconds)
            except Exception as exc:  # noqa: BLE001 - one host must not stop a sweep
                logger.debug(
                    "Discovery ping failed for %s: %s",
                    address,
                    type(exc).__name__,
                )
                return
            if not alive:
                return
            responsive, snmp, candidates = await _probe_and_store(
                session_factory,
                run=persistent_run,
                address=address,
                credentials=credentials,
                settings=settings,
                registry=active_registry,
                snmp_bucket=snmp_bucket,
                identity_probe=identity_probe,
            )
            async with lock:
                counters["responsive"] += int(responsive)
                counters["snmp"] += int(snmp)
                counters["candidates"] += candidates

    cancelled = False
    batch_size = max(1, settings.concurrency * 2)
    try:
        for offset in range(0, len(hosts), batch_size):
            await asyncio.gather(
                *(scan_one(address) for address in hosts[offset : offset + batch_size])
            )
            await _refresh_progress(
                session_factory,
                run_id,
                responsive=counters["responsive"],
                snmp=counters["snmp"],
                candidates=counters["candidates"],
            )
            if await _is_cancelled(session_factory, run_id):
                cancelled = True
                break
    except Exception as exc:
        logger.exception("Discovery run %s failed", run_id)
        await _set_run(
            session_factory,
            run_id,
            status="failed",
            error=f"{type(exc).__name__}: {exc}",
            responsive_hosts=counters["responsive"],
            snmp_hosts=counters["snmp"],
            candidate_count=counters["candidates"],
            finished_at=datetime.now(UTC),
        )
        return

    await _set_run(
        session_factory,
        run_id,
        status="cancelled" if cancelled else "completed",
        responsive_hosts=counters["responsive"],
        snmp_hosts=counters["snmp"],
        candidate_count=counters["candidates"],
        finished_at=datetime.now(UTC),
    )


async def run_discovery_once(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    pinger: PingProbe = _icmp_probe,
    identity_probe: IdentityProbe = probe_identity_details,
) -> int | None:
    run_id = await claim_next_run(session_factory)
    if run_id is None:
        return None
    await execute_run(
        session_factory,
        run_id,
        pinger=pinger,
        identity_probe=identity_probe,
    )
    return run_id


def candidate_states() -> Iterable[str]:
    return ("pending", "needs_profile", "approved", "ignored", "duplicate")
