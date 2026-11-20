"""Derive canonical topology links from stored adjacencies.

The collectors only record what each device reports.  This service turns those
one-sided reports into undirected links: two devices that see each other become
one row, neighbours that match a known device are resolved by MAC, address or
name, and the rest stay unresolved until inventory catches up.

Everything here works on PostgreSQL rows.  Neighbour names, MACs, interfaces
and addresses never become Prometheus labels.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import (
    Device,
    DeviceCollectionState,
    DeviceNeighbor,
    MacEntry,
    TopologyLink,
)

NEIGHBORS_KIND = "neighbors"
DEFAULT_STALE_AFTER_SECONDS = 900.0
STALE_LINK_RETENTION_DAYS = 30
_PROTOCOL_PRIORITY = {"lldp": 0, "cdp": 1, "routeros": 2, "mac": 3}


@dataclass(frozen=True)
class TopologyRefresh:
    links: int
    active: int
    unresolved: int
    stale: int


@dataclass
class _Candidate:
    source_device_id: int
    source_interface: str | None
    target_device_id: int | None
    target_interface: str | None
    site_id: int
    protocol: str
    target_name: str | None
    target_address: str | None
    target_platform: str | None
    last_seen: datetime


def normalize_mac(value: str | None) -> str | None:
    """Return a colon-separated lower-case MAC, or None when unparsable."""
    if not value:
        return None
    digits = re.sub(r"[^0-9a-fA-F]", "", value).lower()
    if len(digits) != 12:
        return None
    return ":".join(digits[index : index + 2] for index in range(0, 12, 2))


class _DeviceIndex:
    """Resolve advertised neighbour identities to inventory rows.

    A synthetic name such as a vendor default is not unique, so each lookup
    key only resolves when it belongs to exactly one device.
    """

    def __init__(self, devices: list[Device]) -> None:
        self._by_mac: dict[str, set[Device]] = {}
        self._by_address: dict[str, set[Device]] = {}
        self._by_name: dict[str, set[Device]] = {}
        for device in devices:
            mac = normalize_mac(device.mac)
            if mac:
                self._by_mac.setdefault(mac, set()).add(device)
            self._by_address.setdefault(str(device.mgmt_ip), set()).add(device)
            for name in (device.name, device.hostname, device.snmp_system_name):
                if name:
                    self._by_name.setdefault(name.strip().lower(), set()).add(device)

    @staticmethod
    def _unique(matches: dict[str, set[Device]], key: str | None) -> Device | None:
        if not key:
            return None
        found = matches.get(key)
        if not found or len(found) != 1:
            return None
        return next(iter(found))

    def resolve(
        self, neighbor: DeviceNeighbor, source_device_id: int
    ) -> Device | None:
        candidates = (
            self.resolve_mac(neighbor.remote_mac),
            self._unique(self._by_address, neighbor.remote_address),
            self._unique(self._by_name, (neighbor.remote_device or "").lower() or None),
        )
        for device in candidates:
            if device is not None and device.id != source_device_id:
                return device
        return None

    def resolve_mac(self, mac: str | None) -> Device | None:
        return self._unique(self._by_mac, normalize_mac(mac))


def _prefer_protocol(first: str, second: str) -> str:
    return (
        first
        if _PROTOCOL_PRIORITY.get(first, 99) <= _PROTOCOL_PRIORITY.get(second, 99)
        else second
    )


def _same_link(left: _Candidate, right: _Candidate) -> bool:
    if (
        left.site_id != right.site_id
        or left.source_device_id != right.source_device_id
        or left.target_device_id != right.target_device_id
    ):
        return False
    if left.target_device_id is None:
        if (left.target_name or "").lower() != (right.target_name or "").lower():
            return False
        if (left.target_address or "") != (right.target_address or ""):
            return False
    interface_match = (
        left.source_interface == right.source_interface
        or not left.source_interface
        or not right.source_interface
    )
    target_interface_match = (
        left.target_interface == right.target_interface
        or not left.target_interface
        or not right.target_interface
    )
    return interface_match and target_interface_match


def _merge(target: _Candidate, extra: _Candidate) -> None:
    if not target.source_interface and extra.source_interface:
        target.source_interface = extra.source_interface
    if not target.target_interface and extra.target_interface:
        target.target_interface = extra.target_interface
    target.protocol = _prefer_protocol(target.protocol, extra.protocol)
    target.target_name = target.target_name or extra.target_name
    target.target_address = target.target_address or extra.target_address
    target.target_platform = target.target_platform or extra.target_platform
    target.last_seen = max(target.last_seen, extra.last_seen)


def _build_candidates(
    rows: list[tuple[DeviceNeighbor, Device]],
    index: _DeviceIndex,
) -> list[_Candidate]:
    candidates: list[_Candidate] = []
    for neighbor, device in rows:
        remote = index.resolve(neighbor, device.id)
        local = (str(device.id), neighbor.local_interface or "")
        if remote is None:
            candidates.append(
                _Candidate(
                    source_device_id=device.id,
                    source_interface=neighbor.local_interface,
                    target_device_id=None,
                    target_interface=neighbor.remote_interface,
                    site_id=device.site_id,
                    protocol=neighbor.protocol,
                    target_name=neighbor.remote_device,
                    target_address=neighbor.remote_address,
                    target_platform=neighbor.remote_platform,
                    last_seen=neighbor.last_seen_at,
                )
            )
            continue

        remote_side = (str(remote.id), neighbor.remote_interface or "")
        source_id: int
        source_interface: str | None
        target_id: int
        target_interface: str | None
        if local <= remote_side:
            source_id, source_interface = device.id, neighbor.local_interface
            target_id, target_interface = remote.id, neighbor.remote_interface
        else:
            source_id, source_interface = remote.id, neighbor.remote_interface
            target_id, target_interface = device.id, neighbor.local_interface
        candidates.append(
            _Candidate(
                source_device_id=source_id,
                source_interface=source_interface,
                target_device_id=target_id,
                target_interface=target_interface,
                site_id=device.site_id,
                protocol=neighbor.protocol,
                target_name=remote.name,
                target_address=str(remote.mgmt_ip),
                target_platform=neighbor.remote_platform,
                last_seen=neighbor.last_seen_at,
            )
        )
    return candidates


def _neighbor_interfaces(rows: list[tuple[DeviceNeighbor, Device]]) -> set[tuple[int, str]]:
    return {
        (device.id, neighbor.local_interface.strip().lower())
        for neighbor, device in rows
        if neighbor.local_interface
    }


def _build_mac_candidates(
    rows: list[tuple[MacEntry, Device]],
    index: _DeviceIndex,
    neighbor_interfaces: set[tuple[int, str]],
) -> list[_Candidate]:
    """Derive switch-to-host links from learned MAC addresses.

    Only unicast MACs that resolve to exactly one inventory device in the same
    site are used, and only on interfaces without a neighbour: a MAC learned
    behind a neighbour belongs to a device further downstream, not to the
    switch port itself.
    """
    candidates: list[_Candidate] = []
    for entry, device in rows:
        mac = normalize_mac(entry.mac)
        if mac is None or not entry.interface:
            continue
        if int(mac[:2], 16) & 1:
            continue
        if (device.id, entry.interface.strip().lower()) in neighbor_interfaces:
            continue
        host = index.resolve_mac(mac)
        if host is None or host.id == device.id or host.site_id != device.site_id:
            continue

        local = (str(device.id), entry.interface)
        remote_side = (str(host.id), "")
        if local <= remote_side:
            source_id, source_interface = device.id, entry.interface
            target_id, target_interface = host.id, None
        else:
            source_id, source_interface = host.id, None
            target_id, target_interface = device.id, entry.interface
        candidates.append(
            _Candidate(
                source_device_id=source_id,
                source_interface=source_interface,
                target_device_id=target_id,
                target_interface=target_interface,
                site_id=device.site_id,
                protocol="mac",
                target_name=host.name,
                target_address=str(host.mgmt_ip),
                target_platform=None,
                last_seen=entry.last_seen_at,
            )
        )
    return candidates


def _merge_candidates(candidates: list[_Candidate]) -> list[_Candidate]:
    merged: list[_Candidate] = []
    for candidate in candidates:
        for existing in merged:
            if _same_link(existing, candidate):
                _merge(existing, candidate)
                break
        else:
            merged.append(candidate)
    return merged


def _link_key(candidate: _Candidate) -> str:
    if candidate.target_device_id is None:
        identity = (
            candidate.target_name
            or candidate.target_address
            or candidate.target_platform
            or "unknown"
        )
        return (
            f"{candidate.source_device_id}:{candidate.source_interface or ''}"
            f"|?{identity.lower()}:{candidate.target_interface or ''}"
        )
    return (
        f"{candidate.source_device_id}:{candidate.source_interface or ''}"
        f"|{candidate.target_device_id}:{candidate.target_interface or ''}"
    )


async def refresh_topology_links(
    session: AsyncSession,
    *,
    now: datetime | None = None,
    stale_after_seconds: float = DEFAULT_STALE_AFTER_SECONDS,
) -> TopologyRefresh:
    """Rebuild links from current neighbour rows and persist the result.

    Links missing from this pass are marked stale, not deleted, so the map can
    show a link that disappeared after a device stopped answering.
    """
    moment = now or datetime.now(UTC)
    devices = list(
        await session.scalars(select(Device).where(Device.is_active.is_(True)))
    )
    rows = list(
        await session.execute(
            select(DeviceNeighbor, Device)
            .join(Device, Device.id == DeviceNeighbor.device_id)
            .where(Device.is_active.is_(True))
        )
    )
    mac_rows = list(
        await session.execute(
            select(MacEntry, Device)
            .join(Device, Device.id == MacEntry.device_id)
            .where(Device.is_active.is_(True))
        )
    )
    index = _DeviceIndex(devices)
    neighbour_rows = [(row, device) for row, device in rows]
    candidates = _merge_candidates(
        [
            *_build_candidates(neighbour_rows, index),
            *_build_mac_candidates(
                [(row, device) for row, device in mac_rows],
                index,
                _neighbor_interfaces(neighbour_rows),
            ),
        ]
    )

    existing = {
        row.link_key: row
        for row in await session.scalars(select(TopologyLink))
    }
    stale_before = moment - timedelta(seconds=stale_after_seconds)
    active = 0
    unresolved = 0
    for candidate in candidates:
        key = _link_key(candidate)
        status = "active" if candidate.last_seen >= stale_before else "stale"
        if status == "active":
            active += 1
        if candidate.target_device_id is None:
            unresolved += 1
        row = existing.pop(key, None)
        if row is None:
            row = TopologyLink(
                link_key=key,
                site_id=candidate.site_id,
                source_device_id=candidate.source_device_id,
                target_device_id=candidate.target_device_id,
                source_interface=candidate.source_interface,
                target_interface=candidate.target_interface,
                protocol=candidate.protocol,
                status=status,
                target_name=candidate.target_name,
                target_address=candidate.target_address,
                target_platform=candidate.target_platform,
                first_seen_at=candidate.last_seen,
                last_seen_at=candidate.last_seen,
            )
            session.add(row)
        else:
            row.site_id = candidate.site_id
            row.target_device_id = candidate.target_device_id
            row.source_interface = candidate.source_interface
            row.target_interface = candidate.target_interface
            row.protocol = candidate.protocol
            row.status = status
            row.target_name = candidate.target_name
            row.target_address = candidate.target_address
            row.target_platform = candidate.target_platform
            row.last_seen_at = candidate.last_seen

    stale = 0
    retention_cutoff = moment - timedelta(days=STALE_LINK_RETENTION_DAYS)
    for row in existing.values():
        row.status = "stale"
        if row.last_seen_at < retention_cutoff:
            await session.delete(row)
        else:
            stale += 1
    await session.flush()
    return TopologyRefresh(
        links=len(candidates),
        active=active,
        unresolved=unresolved,
        stale=stale,
    )


async def refresh_topology(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
    stale_after_seconds: float = DEFAULT_STALE_AFTER_SECONDS,
) -> TopologyRefresh:
    async with session_factory() as session:
        result = await refresh_topology_links(
            session, now=now, stale_after_seconds=stale_after_seconds
        )
        await session.commit()
    return result


async def record_collection_state(
    session: AsyncSession,
    device_id: int,
    kind: str,
    *,
    error: str | None = None,
    now: datetime | None = None,
) -> None:
    """Track whether a collection kind last succeeded for one device."""
    moment = now or datetime.now(UTC)
    state = await session.scalar(
        select(DeviceCollectionState).where(
            DeviceCollectionState.device_id == device_id,
            DeviceCollectionState.kind == kind,
        )
    )
    if state is None:
        state = DeviceCollectionState(
            device_id=device_id, kind=kind, last_attempt_at=moment
        )
        session.add(state)
    state.status = "error" if error else "ok"
    state.last_attempt_at = moment
    state.error = error[:500] if error else None
    if error is None:
        state.last_success_at = moment
