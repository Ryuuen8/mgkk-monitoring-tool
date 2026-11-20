"""Replay a recorded LLDP/CDP walk and derive links from it."""

import asyncio
from datetime import UTC, datetime
from typing import Any

from app.collectors.cisco.collector import _merge_neighbors, poll_cdp_neighbors
from app.collectors.generic_snmp import collector as generic
from app.models import Device, Site, TopologyLink
from app.services.topology import refresh_topology_links
from app.worker import save_neighbors
from pysnmp.hlapi.v3arch import asyncio as hlapi
from sqlalchemy import select

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


async def _replay(agent: Any) -> tuple[list[Any], list[Any]]:
    engine = hlapi.SnmpEngine()
    try:
        target = await hlapi.UdpTransportTarget.create(
            (agent.host, agent.port), timeout=0.5, retries=0
        )
        auth = hlapi.CommunityData(agent.community, mpModel=1)
        for _ in range(20):
            try:
                lldp = await generic.poll_lldp_neighbors(engine, auth, target)
                cdp = await poll_cdp_neighbors(engine, auth, target)
            except OSError:
                pass
            else:
                # A freshly started agent can answer one table before it has
                # loaded the rest; wait for both protocols to be complete.
                if lldp and cdp and any(item.remote_mac for item in lldp):
                    return lldp, cdp
            await asyncio.sleep(0.25)
        raise AssertionError("snmpsim did not serve the full LLDP/CDP walk")
    finally:
        engine.close_dispatcher()


async def test_recorded_lldp_and_cdp_walk_drives_one_link(
    snmpsim_agent: Any, session
) -> None:
    agent = snmpsim_agent("cisco-neighbors.snmprec")
    lldp, cdp = await _replay(agent)

    core = next(item for item in lldp if item.remote_device == "core-sw-1")
    assert core.protocol == "lldp"
    assert core.local_interface == "GigabitEthernet1/0/1"
    assert core.remote_interface == "GigabitEthernet1/0/24"
    assert core.remote_mac == "aa:bb:cc:dd:ee:01"
    assert core.capabilities == "bridge,router"
    assert {item.remote_device for item in lldp} == {"core-sw-1", "edge-sw-2"}

    assert len(cdp) == 1
    assert cdp[0].protocol == "cdp"
    assert cdp[0].remote_device == "core-sw-1"
    assert cdp[0].remote_address == "192.0.2.1"

    site = Site(code="RW", name="Replay")
    session.add(site)
    await session.flush()
    local = Device(
        site_id=site.id, site=site, name="lab-c9300", mgmt_ip="192.0.2.1"
    )
    peer = Device(
        site_id=site.id,
        site=site,
        name="core-sw-1",
        mgmt_ip="192.0.2.2",
        mac="aa:bb:cc:dd:ee:01",
    )
    session.add_all([local, peer])
    await session.flush()

    await save_neighbors(session, local, _merge_neighbors([*lldp, *cdp]))
    await session.commit()
    await refresh_topology_links(session, now=NOW)
    await session.commit()

    links = list(await session.scalars(select(TopologyLink)))
    assert len(links) == 2
    link = next(item for item in links if item.target_device_id == peer.id)
    assert link.source_interface == "GigabitEthernet1/0/1"
    assert link.target_interface == "GigabitEthernet1/0/24"
    assert link.target_name == "core-sw-1"
    unresolved = next(item for item in links if item.target_device_id is None)
    assert unresolved.target_name == "edge-sw-2"
    assert unresolved.target_interface == "GigabitEthernet1/0/1"
