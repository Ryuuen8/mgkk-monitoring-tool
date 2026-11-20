"""Routing tables and OSPF/BGP adjacencies from standard SNMP MIBs.

Only IP-FORWARD-MIB / IP-MIB / OSPF-MIB / BGP4-MIB are read here; vendor MIBs
belong in vendor collectors.  Prefixes, next hops and neighbour identifiers
stay out of Prometheus: the worker turns them into PostgreSQL rows and exports
per-device counts only.
"""

from __future__ import annotations

import ipaddress
import logging
from typing import Any

from app.collectors.base import RouteEntry, RoutingNeighborState
from app.collectors.generic_snmp import collector as generic

logger = logging.getLogger(__name__)

IP_CIDR_ROUTE_COLUMNS = {
    "destination": "1.3.6.1.2.1.4.24.4.1.1",
    "mask": "1.3.6.1.2.1.4.24.4.1.2",
    "next_hop": "1.3.6.1.2.1.4.24.4.1.4",
    "if_index": "1.3.6.1.2.1.4.24.4.1.5",
    "type": "1.3.6.1.2.1.4.24.4.1.6",
    "proto": "1.3.6.1.2.1.4.24.4.1.7",
    "metric": "1.3.6.1.2.1.4.24.4.1.11",
}
IP_ROUTE_COLUMNS = {
    "destination": "1.3.6.1.2.1.4.21.1.1",
    "if_index": "1.3.6.1.2.1.4.21.1.2",
    "metric": "1.3.6.1.2.1.4.21.1.3",
    "next_hop": "1.3.6.1.2.1.4.21.1.7",
    "type": "1.3.6.1.2.1.4.21.1.8",
    "proto": "1.3.6.1.2.1.4.21.1.9",
    "mask": "1.3.6.1.2.1.4.21.1.11",
}
OSPF_NEIGHBOR_COLUMNS = {
    "router_id": "1.3.6.1.2.1.14.10.1.3",
    "state": "1.3.6.1.2.1.14.10.1.6",
}
BGP_PEER_COLUMNS = {
    "state": "1.3.6.1.2.1.15.3.1.2",
    "remote_as": "1.3.6.1.2.1.15.3.1.9",
}

#: IANA ipRouteProtocol values that map to a stable route label.
_ROUTE_PROTOCOLS = {2: "local", 3: "static", 8: "rip", 13: "ospf", 14: "bgp"}
#: ipCidrRouteType / ipRouteType value for a directly connected route.
_ROUTE_TYPE_LOCAL = 3
_OSPF_STATES = {
    1: "down",
    2: "attempt",
    3: "init",
    4: "twoWay",
    5: "exchangeStart",
    6: "exchange",
    7: "loading",
    8: "full",
}
_BGP_STATES = {
    1: "idle",
    2: "connect",
    3: "active",
    4: "openSent",
    5: "openConfirm",
    6: "established",
}


def mask_prefix_length(mask: str | None) -> int | None:
    """Return the prefix length of a dotted IPv4 mask."""
    if not mask:
        return None
    try:
        return ipaddress.ip_network(f"0.0.0.0/{mask}", strict=False).prefixlen
    except ValueError:
        return None


def _route_protocol(proto_code: int | None, type_code: int | None) -> str:
    if type_code == _ROUTE_TYPE_LOCAL:
        return "connected"
    return _ROUTE_PROTOCOLS.get(proto_code or 0, "other")


def _route_label(value: Any) -> str | None:
    text = generic.text_value(value)
    return text.strip() if text else None


async def _interface_names(
    engine: Any, auth: Any, target: Any
) -> dict[int, str]:
    try:
        table = await generic.snmp_walk(engine, auth, target, generic.IF_NAME)
    except OSError:
        return {}
    return {
        index: name
        for index, value in table.items()
        if (name := generic.text_value(value))
    }


def parse_route_tables(
    tables: dict[str, dict[str, Any]],
    interface_names: dict[int, str],
    *,
    legacy: bool = False,
) -> list[RouteEntry]:
    """Turn raw route-table columns into normalised entries.

    The CIDR table's multi-part index means columns are joined by their full
    OID suffix.  The legacy table is indexed by destination only.
    """
    destinations = tables.get("destination", {})
    entries: list[RouteEntry] = []
    for suffix, raw_destination in destinations.items():
        destination: str | None
        if legacy:
            parts = suffix.split(".")
            if len(parts) != 4 or not all(part.isdigit() for part in parts):
                continue
            destination = ".".join(parts)
        else:
            destination = _route_label(raw_destination)
        if not destination:
            continue
        prefix_length = mask_prefix_length(_route_label(tables["mask"].get(suffix)))
        if prefix_length is None:
            continue
        if_index = generic.snmp_int(tables["if_index"].get(suffix))
        metric = generic.snmp_int(tables["metric"].get(suffix))
        entries.append(
            RouteEntry(
                destination=destination,
                prefix_length=prefix_length,
                next_hop=_route_label(tables["next_hop"].get(suffix)),
                out_interface=(
                    interface_names.get(if_index)
                    if if_index is not None
                    else None
                ),
                protocol=_route_protocol(
                    generic.snmp_int(tables["proto"].get(suffix)),
                    generic.snmp_int(tables["type"].get(suffix)),
                ),
                metric=metric,
                is_default=prefix_length == 0,
            )
        )
    return sorted(
        entries,
        key=lambda entry: (
            entry.destination,
            entry.prefix_length,
            entry.next_hop or "",
        ),
    )


async def poll_routes(engine: Any, auth: Any, target: Any) -> list[RouteEntry]:
    """Read ipCidrRouteTable, falling back to the legacy ipRouteTable."""
    interface_names = await _interface_names(engine, auth, target)
    tables: dict[str, dict[str, Any]] = {}
    try:
        tables = {
            name: await generic.snmp_walk_raw(engine, auth, target, oid)
            for name, oid in IP_CIDR_ROUTE_COLUMNS.items()
        }
    except OSError:
        logger.info("ipCidrRouteTable unavailable")
    if tables.get("destination"):
        return parse_route_tables(tables, interface_names)

    legacy: dict[str, dict[str, Any]] = {}
    try:
        legacy = {
            name: await generic.snmp_walk_raw(engine, auth, target, oid)
            for name, oid in IP_ROUTE_COLUMNS.items()
        }
    except OSError:
        logger.info("ipRouteTable unavailable")
    return parse_route_tables(legacy, interface_names, legacy=True)


async def poll_ospf_neighbors(
    engine: Any, auth: Any, target: Any
) -> list[RoutingNeighborState]:
    tables: dict[str, dict[str, Any]] = {}
    try:
        tables = {
            name: await generic.snmp_walk_raw(engine, auth, target, oid)
            for name, oid in OSPF_NEIGHBOR_COLUMNS.items()
        }
    except OSError:
        logger.info("OSPF-MIB neighbor table unavailable")
        return []

    neighbors: list[RoutingNeighborState] = []
    for suffix in tables.get("state", {}):
        state_code = generic.snmp_int(tables["state"].get(suffix))
        router_id = _route_label(tables["router_id"].get(suffix))
        address = ".".join(suffix.split(".")[:4])
        neighbors.append(
            RoutingNeighborState(
                protocol="ospf",
                neighbor_id=router_id or address,
                state=_OSPF_STATES.get(state_code or 0, "unknown"),
                state_code=state_code,
                up=state_code == 8,
            )
        )
    return neighbors


async def poll_bgp_peers(
    engine: Any, auth: Any, target: Any
) -> list[RoutingNeighborState]:
    tables: dict[str, dict[str, Any]] = {}
    try:
        tables = {
            name: await generic.snmp_walk_raw(engine, auth, target, oid)
            for name, oid in BGP_PEER_COLUMNS.items()
        }
    except OSError:
        logger.info("BGP4-MIB peer table unavailable")
        return []

    peers: list[RoutingNeighborState] = []
    for suffix in tables.get("state", {}):
        state_code = generic.snmp_int(tables["state"].get(suffix))
        address = ".".join(suffix.split(".")[:4]) if suffix.count(".") >= 3 else suffix
        peers.append(
            RoutingNeighborState(
                protocol="bgp",
                neighbor_id=address,
                state=_BGP_STATES.get(state_code or 0, "unknown"),
                state_code=state_code,
                remote_as=generic.snmp_int(tables["remote_as"].get(suffix)),
                up=state_code == 6,
            )
        )
    return peers


async def poll_routing(
    engine: Any, auth: Any, target: Any
) -> tuple[list[RouteEntry], list[RoutingNeighborState]]:
    """Read routes and routing adjacencies over an existing SNMP session."""
    routes = await poll_routes(engine, auth, target)
    neighbors = [
        *await poll_ospf_neighbors(engine, auth, target),
        *await poll_bgp_peers(engine, auth, target),
    ]
    return routes, neighbors
