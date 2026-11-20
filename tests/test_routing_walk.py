"""Routing replay tests: IP-FORWARD, OSPF and BGP walks into PostgreSQL."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from app.collectors.base import RouteEntry, RoutingNeighborState
from app.collectors.routing import (
    mask_prefix_length,
    parse_route_tables,
    poll_routing,
)
from app.models import (
    AlertEvent,
    Device,
    RoutingNeighbor,
    RoutingRoute,
    RoutingSnapshot,
    Site,
)
from app.worker import ROUTING_SNAPSHOT_RETENTION, save_routing, telemetry
from pysnmp.hlapi.v3arch import asyncio as hlapi
from sqlalchemy import func, select

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


async def _replay(agent: Any) -> tuple[list[RouteEntry], list[RoutingNeighborState]]:
    engine = hlapi.SnmpEngine()
    try:
        target = await hlapi.UdpTransportTarget.create(
            (agent.host, agent.port), timeout=0.5, retries=0
        )
        auth = hlapi.CommunityData(agent.community, mpModel=1)
        for _ in range(20):
            try:
                routes, neighbors = await poll_routing(engine, auth, target)
            except OSError:
                pass
            else:
                if routes and neighbors and all(
                    route.out_interface for route in routes
                ):
                    return routes, neighbors
            await asyncio.sleep(0.25)
        raise AssertionError("snmpsim did not serve the full routing walk")
    finally:
        engine.close_dispatcher()


async def test_recorded_routing_walk_produces_routes_and_neighbors(
    snmpsim_agent: Any,
) -> None:
    agent = snmpsim_agent("cisco-routing.snmprec")
    routes, neighbors = await _replay(agent)

    assert len(routes) == 4
    default = routes[0]
    assert (default.destination, default.prefix_length) == ("0.0.0.0", 0)
    assert default.next_hop == "192.0.2.254"
    assert default.out_interface == "GigabitEthernet0/1"
    assert default.protocol == "static"
    assert default.is_default is True

    connected = next(route for route in routes if route.destination == "10.0.0.0")
    assert connected.prefix_length == 24
    assert connected.protocol == "connected"
    assert connected.out_interface == "GigabitEthernet0/0"

    ospf = next(route for route in routes if route.destination == "172.16.0.0")
    assert ospf.protocol == "ospf"
    assert ospf.metric == 110
    assert [route.is_default for route in routes] == [True, False, False, False]

    ospf_neighbors = {
        state.neighbor_id: state for state in neighbors if state.protocol == "ospf"
    }
    assert ospf_neighbors["10.0.0.1"].state == "full"
    assert ospf_neighbors["10.0.0.1"].up is True
    assert ospf_neighbors["10.0.0.5"].state == "init"
    assert ospf_neighbors["10.0.0.5"].up is False

    bgp_peers = {
        state.neighbor_id: state for state in neighbors if state.protocol == "bgp"
    }
    assert bgp_peers["192.0.2.9"].state == "established"
    assert bgp_peers["192.0.2.9"].remote_as == 65001
    assert bgp_peers["192.0.2.9"].up is True
    assert bgp_peers["192.0.2.10"].state == "idle"
    assert bgp_peers["192.0.2.10"].up is False


def test_parse_legacy_route_table() -> None:
    tables = {
        "destination": {"10.0.0.0": "10.0.0.0", "0.0.0.0": "0.0.0.0"},
        "mask": {"10.0.0.0": "255.255.255.0", "0.0.0.0": "0.0.0.0"},
        "next_hop": {"10.0.0.0": "0.0.0.0", "0.0.0.0": "192.0.2.254"},
        "if_index": {"10.0.0.0": 1, "0.0.0.0": 2},
        "metric": {"10.0.0.0": 0, "0.0.0.0": 1},
        "type": {"10.0.0.0": 3, "0.0.0.0": 1},
        "proto": {"10.0.0.0": 2, "0.0.0.0": 3},
    }

    routes = parse_route_tables(
        tables, {1: "eth0", 2: "eth1"}, legacy=True
    )

    assert [route.destination for route in routes] == ["0.0.0.0", "10.0.0.0"]
    assert routes[0].is_default is True
    assert routes[0].next_hop == "192.0.2.254"
    assert routes[1].protocol == "connected"
    assert routes[1].out_interface == "eth0"
    assert mask_prefix_length("255.255.0.0") == 16
    assert mask_prefix_length("not-a-mask") is None


def _device(site: Site, name: str) -> Device:
    return Device(site_id=site.id, site=site, name=name, mgmt_ip="192.0.2.1")


def _route(gateway: str) -> list[RouteEntry]:
    return [
        RouteEntry(
            destination="0.0.0.0",
            prefix_length=0,
            next_hop=gateway,
            out_interface="GigabitEthernet0/1",
            protocol="static",
            metric=1,
            is_default=True,
        ),
        RouteEntry(
            destination="10.0.0.0",
            prefix_length=24,
            next_hop="0.0.0.0",
            out_interface="GigabitEthernet0/0",
            protocol="connected",
            metric=0,
        ),
    ]


def _neighbors(state: str) -> list[RoutingNeighborState]:
    return [
        RoutingNeighborState(
            protocol="ospf",
            neighbor_id="10.0.0.1",
            state=state,
            state_code=8 if state == "full" else 3,
            up=state == "full",
        ),
        RoutingNeighborState(
            protocol="bgp",
            neighbor_id="192.0.2.9",
            state="established",
            state_code=6,
            remote_as=65001,
            up=True,
        ),
    ]


async def test_save_routing_detects_gateway_changes_and_prunes(session) -> None:
    site = Site(code="RT", name="Routing")
    session.add(site)
    await session.flush()
    device = _device(site, "edge-router")
    session.add(device)
    await session.flush()

    await save_routing(session, device, _route("192.0.2.254"), _neighbors("full"))
    await session.commit()

    snapshot = await session.scalar(select(RoutingSnapshot))
    assert snapshot is not None
    assert snapshot.route_count == 2
    assert snapshot.default_gateway == "192.0.2.254"
    assert snapshot.default_interface == "GigabitEthernet0/1"
    routes = list(await session.scalars(select(RoutingRoute)))
    assert len(routes) == 2

    neighbor = await session.scalar(select(RoutingNeighbor))
    assert neighbor is not None
    assert neighbor.protocol == "ospf"
    assert neighbor.state == "full"
    assert neighbor.up is True
    counters = telemetry.device_counters()
    assert ("edge-router", "RT") not in counters.get(
        "default_route_changes_total", {}
    )

    await save_routing(session, device, _route("192.0.2.253"), _neighbors("init"))
    await session.commit()

    alert = await session.scalar(
        select(AlertEvent).where(AlertEvent.alertname == "DefaultRouteChanged")
    )
    assert alert is not None
    assert alert.status == "firing"
    assert alert.labels["gateway"] == "192.0.2.253"
    assert alert.annotations["previous_gateway"] == "192.0.2.254"
    counters = telemetry.device_counters()
    assert counters["default_route_changes_total"][("edge-router", "RT")] == 1.0

    neighbor = await session.scalar(
        select(RoutingNeighbor).where(RoutingNeighbor.protocol == "ospf")
    )
    assert neighbor is not None
    assert neighbor.state == "init"
    assert neighbor.up is False

    moment = NOW
    for step in range(ROUTING_SNAPSHOT_RETENTION + 2):
        await save_routing(
            session,
            device,
            _route("192.0.2.253"),
            _neighbors("full"),
            now=moment + timedelta(minutes=step),
        )
    await session.commit()
    remaining = await session.scalar(
        select(func.count()).select_from(RoutingSnapshot)
    )
    assert remaining == ROUTING_SNAPSHOT_RETENTION

    await save_routing(
        session, device, _route("192.0.2.253"), _neighbors("full")
    )
    await session.commit()
    assert (
        await session.scalar(select(func.count()).select_from(RoutingRoute))
        == ROUTING_SNAPSHOT_RETENTION * 2
    )
    assert (
        await session.scalar(select(func.count()).select_from(AlertEvent)) == 1
    )
