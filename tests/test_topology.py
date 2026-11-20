"""Topology derivation: neighbour resolution, link merging, and freshness."""

from datetime import UTC, datetime, timedelta

from app.models import (
    Device,
    DeviceCollectionState,
    DeviceNeighbor,
    MacEntry,
    Site,
    TopologyLink,
)
from app.services.topology import (
    NEIGHBORS_KIND,
    normalize_mac,
    record_collection_state,
    refresh_topology_links,
)
from sqlalchemy import select

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


async def _site(session, code: str = "TP") -> Site:
    site = Site(code=code, name=f"Site {code}")
    session.add(site)
    await session.flush()
    return site


async def _device(
    session,
    site: Site,
    name: str,
    *,
    address: str,
    mac: str | None = None,
    hostname: str | None = None,
) -> Device:
    device = Device(
        site_id=site.id,
        site=site,
        name=name,
        hostname=hostname,
        mgmt_ip=address,
        mac=mac,
        poll_interval_seconds=60,
    )
    session.add(device)
    await session.flush()
    return device


async def _neighbor(
    session,
    device: Device,
    *,
    protocol: str = "lldp",
    local_interface: str,
    remote_device: str | None = None,
    remote_interface: str | None = None,
    remote_address: str | None = None,
    remote_mac: str | None = None,
    seen_at: datetime = NOW,
) -> DeviceNeighbor:
    row = DeviceNeighbor(
        device_id=device.id,
        protocol=protocol,
        local_interface=local_interface,
        remote_device=remote_device,
        remote_interface=remote_interface,
        remote_address=remote_address,
        remote_mac=remote_mac,
        first_seen_at=seen_at,
        last_seen_at=seen_at,
    )
    session.add(row)
    await session.flush()
    return row


async def _mac(
    session,
    device: Device,
    mac: str,
    *,
    interface: str | None,
    vlan_id: int = 1,
    seen_at: datetime = NOW,
) -> MacEntry:
    row = MacEntry(
        device_id=device.id,
        vlan_id=vlan_id,
        mac=mac,
        interface=interface,
        first_seen_at=seen_at,
        last_seen_at=seen_at,
    )
    session.add(row)
    await session.flush()
    return row


def test_normalize_mac_accepts_common_notations():
    assert normalize_mac("AA-BB-CC-DD-EE-01") == "aa:bb:cc:dd:ee:01"
    assert normalize_mac("aabb.ccdd.ee01") == "aa:bb:cc:dd:ee:01"
    assert normalize_mac("aa:bb:cc:dd:ee:01") == "aa:bb:cc:dd:ee:01"
    assert normalize_mac("not-a-mac") is None
    assert normalize_mac(None) is None


async def test_links_resolve_by_mac_address_and_name(session):
    site = await _site(session)
    core = await _device(
        session,
        site,
        "core-sw-1",
        address="192.0.2.1",
        mac="aa:bb:cc:dd:ee:01",
    )
    by_mac = await _device(
        session, site, "edge-by-mac", address="192.0.2.2",
        mac="aa:bb:cc:dd:ee:02",
    )
    by_address = await _device(session, site, "edge-by-address", address="192.0.2.3")
    by_name = await _device(
        session, site, "edge-by-name", address="192.0.2.4", hostname="Access-SW-4"
    )
    await _neighbor(
        session, core, local_interface="Gi0/1",
        remote_mac="aa:bb:cc:dd:ee:02", remote_interface="Gi1/0/1",
    )
    await _neighbor(
        session, core, protocol="cdp", local_interface="Gi0/2",
        remote_address="192.0.2.3", remote_interface="Gi0/5",
    )
    await _neighbor(
        session, core, local_interface="Gi0/3",
        remote_device="access-sw-4", remote_interface="Gi0/0",
    )
    await _neighbor(
        session, core, local_interface="Gi0/4", remote_device="unmanaged-ap"
    )
    await session.commit()

    result = await refresh_topology_links(session, now=NOW)
    await session.commit()

    assert result.links == 4
    assert result.active == 4
    assert result.unresolved == 1
    links = list(await session.scalars(select(TopologyLink)))
    resolved = {
        (link.source_device_id, link.source_interface): link
        for link in links
        if link.target_device_id is not None
    }
    assert resolved[(core.id, "Gi0/1")].target_device_id == by_mac.id
    assert resolved[(core.id, "Gi0/2")].target_device_id == by_address.id
    assert resolved[(core.id, "Gi0/3")].target_device_id == by_name.id
    unresolved = next(
        link for link in links if link.target_device_id is None
    )
    assert unresolved.target_name == "unmanaged-ap"
    assert unresolved.source_device_id == core.id
    assert unresolved.status == "active"


async def test_two_sided_reports_merge_into_one_link(session):
    site = await _site(session, "TM")
    first = await _device(session, site, "sw-a", address="198.51.100.1")
    second = await _device(session, site, "sw-b", address="198.51.100.2")
    await _neighbor(
        session, first, protocol="cdp", local_interface="Gi0/1",
        remote_device="sw-b", remote_interface="Gi0/2",
    )
    await _neighbor(
        session, second, local_interface="Gi0/2",
        remote_device="sw-a", remote_interface="Gi0/1",
    )
    await session.commit()

    result = await refresh_topology_links(session, now=NOW)
    await session.commit()

    assert result.links == 1
    link = await session.scalar(select(TopologyLink))
    assert link is not None
    assert link.source_device_id == first.id
    assert link.source_interface == "Gi0/1"
    assert link.target_device_id == second.id
    assert link.target_interface == "Gi0/2"
    # LLDP is preferred when one side reports each protocol.
    assert link.protocol == "lldp"


async def test_unknown_remote_interface_fills_in_from_the_other_side(session):
    site = await _site(session, "TU")
    first = await _device(session, site, "sw-a", address="198.51.100.11")
    second = await _device(session, site, "sw-b", address="198.51.100.12")
    await _neighbor(
        session, first, local_interface="Gi0/1", remote_device="sw-b"
    )
    await _neighbor(
        session, second, protocol="cdp", local_interface="Gi0/2",
        remote_device="sw-a", remote_interface="Gi0/1",
    )
    await session.commit()

    result = await refresh_topology_links(session, now=NOW)
    await session.commit()

    assert result.links == 1
    link = await session.scalar(select(TopologyLink))
    assert link is not None
    assert (link.source_interface, link.target_interface) == ("Gi0/1", "Gi0/2")


async def test_ambiguous_remote_name_is_not_guessed(session):
    site = await _site(session, "TA")
    core = await _device(session, site, "core", address="203.0.113.1")
    await _device(session, site, "dup-one", address="203.0.113.2", hostname="sw")
    await _device(session, site, "dup-two", address="203.0.113.3", hostname="sw")
    await _neighbor(
        session, core, local_interface="Gi0/1", remote_device="sw"
    )
    await session.commit()

    result = await refresh_topology_links(session, now=NOW)
    await session.commit()

    assert result.unresolved == 1
    link = await session.scalar(select(TopologyLink))
    assert link is not None and link.target_device_id is None


async def test_removed_neighbors_mark_links_stale_and_expire(session):
    site = await _site(session, "TS")
    first = await _device(session, site, "sw-a", address="203.0.113.11")
    second = await _device(session, site, "sw-b", address="203.0.113.12")
    neighbor = await _neighbor(
        session, first, local_interface="Gi0/1",
        remote_device="sw-b", remote_interface="Gi0/2",
    )
    await session.commit()

    await refresh_topology_links(session, now=NOW)
    await session.commit()

    await session.delete(neighbor)
    await session.commit()

    result = await refresh_topology_links(session, now=NOW + timedelta(hours=1))
    await session.commit()
    link = await session.scalar(
        select(TopologyLink).where(TopologyLink.target_device_id == second.id)
    )
    assert link is not None
    assert link.status == "stale"
    assert result.stale == 1

    result = await refresh_topology_links(session, now=NOW + timedelta(days=40))
    await session.commit()
    assert result.stale == 0
    assert await session.scalar(select(TopologyLink)) is None


async def test_old_neighbor_reports_mark_the_link_stale(session):
    site = await _site(session, "TO")
    first = await _device(session, site, "sw-a", address="203.0.113.21")
    await _device(session, site, "sw-b", address="203.0.113.22")
    await _neighbor(
        session, first, local_interface="Gi0/1",
        remote_device="sw-b", remote_interface="Gi0/2",
        seen_at=NOW - timedelta(hours=2),
    )
    await session.commit()

    result = await refresh_topology_links(
        session, now=NOW, stale_after_seconds=900
    )
    await session.commit()

    assert result.active == 0
    link = await session.scalar(select(TopologyLink))
    assert link is not None and link.status == "stale"


async def test_inactive_devices_do_not_produce_links(session):
    site = await _site(session, "TI")
    first = await _device(session, site, "sw-a", address="203.0.113.31")
    second = await _device(session, site, "sw-b", address="203.0.113.32")
    second.is_active = False
    await _neighbor(
        session, first, local_interface="Gi0/1",
        remote_device="sw-b", remote_interface="Gi0/2",
    )
    await session.commit()

    result = await refresh_topology_links(session, now=NOW)
    await session.commit()

    assert result.unresolved == 1
    link = await session.scalar(select(TopologyLink))
    assert link is not None and link.target_device_id is None


async def test_mac_table_links_known_hosts_only(session):
    site = await _site(session, "ML")
    switch = await _device(session, site, "sw-l2", address="198.51.100.51")
    host = await _device(
        session, site, "pc-1", address="198.51.100.52", mac="aa:bb:cc:dd:ee:99"
    )
    other_site = await _site(session, "MX")
    remote = await _device(
        session, other_site, "far-host", address="198.51.100.53",
        mac="aa:bb:cc:dd:ee:bb",
    )
    await _mac(session, switch, "aa:bb:cc:dd:ee:99", interface="Gi1/0/5")
    await _mac(session, switch, "aa:bb:cc:dd:ee:77", interface="Gi1/0/6", vlan_id=2)
    await _mac(session, switch, "01:00:5e:00:00:fb", interface="Gi1/0/7", vlan_id=3)
    await _mac(session, switch, "aa:bb:cc:dd:ee:bb", interface="Gi1/0/8", vlan_id=4)
    await _mac(session, switch, "aa:bb:cc:dd:ee:99", interface=None, vlan_id=5)
    await session.commit()

    result = await refresh_topology_links(session, now=NOW)
    await session.commit()

    assert result.links == 1
    link = await session.scalar(select(TopologyLink))
    assert link is not None
    assert link.protocol == "mac"
    assert (link.source_device_id, link.source_interface) == (switch.id, "Gi1/0/5")
    assert link.target_device_id == host.id
    assert link.status == "active"
    assert remote.id not in {link.source_device_id, link.target_device_id}


async def test_mac_table_skips_ports_already_resolved_by_neighbors(session):
    site = await _site(session, "MN")
    switch = await _device(session, site, "sw-l3", address="198.51.100.61")
    host = await _device(
        session, site, "pc-2", address="198.51.100.62", mac="aa:bb:cc:dd:ee:88"
    )
    await _neighbor(
        session, switch, protocol="cdp", local_interface="Gi1/0/9",
        remote_device="pc-2", remote_interface="eth0",
    )
    await _mac(session, switch, "aa:bb:cc:dd:ee:88", interface="Gi1/0/9")
    await session.commit()

    result = await refresh_topology_links(session, now=NOW)
    await session.commit()

    assert result.links == 1
    link = await session.scalar(select(TopologyLink))
    assert link is not None
    assert link.protocol == "cdp"
    assert {link.source_device_id, link.target_device_id} == {switch.id, host.id}


async def test_collection_state_remembers_last_success(session):
    site = await _site(session, "TC")
    device = await _device(session, site, "sw-state", address="203.0.113.41")

    await record_collection_state(
        session, device.id, NEIGHBORS_KIND, now=NOW
    )
    await session.commit()
    state = await session.scalar(select(DeviceCollectionState))
    assert state is not None
    assert state.status == "ok"
    assert state.last_success_at == NOW
    assert state.error is None

    later = NOW + timedelta(minutes=5)
    await record_collection_state(
        session, device.id, NEIGHBORS_KIND, error="TimeoutError", now=later
    )
    await session.commit()
    state = await session.scalar(
        select(DeviceCollectionState).where(
            DeviceCollectionState.device_id == device.id
        )
    )
    assert state is not None
    assert state.status == "error"
    assert state.last_success_at == NOW
    assert state.error == "TimeoutError"

    await record_collection_state(
        session, device.id, NEIGHBORS_KIND, now=later + timedelta(minutes=5)
    )
    await session.commit()
    state = await session.scalar(select(DeviceCollectionState))
    assert state is not None
    assert state.status == "ok"
    assert state.error is None
