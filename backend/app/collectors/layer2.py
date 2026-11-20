"""VLANs, port membership, MAC tables and spanning tree from standard MIBs.

Q-BRIDGE-MIB and BRIDGE-MIB cover switches of any vendor.  Cisco names come
from CISCO-VTP-MIB and access VLANs from CISCO-VLAN-MEMBERSHIP-MIB; Cisco
BRIDGE-MIB instances are walked once per VLAN through ``community@vlan`` or a
``vlan-N`` context by :func:`poll_vlan_bridge`.

VLAN IDs, ports and MAC addresses are stored in PostgreSQL and never become
metric labels.
"""

from __future__ import annotations

import logging
from typing import Any

from app.collectors.base import (
    BridgeData,
    Layer2Result,
    MacData,
    PortVlanData,
    StpPortData,
    VlanData,
)
from app.collectors.generic_snmp import collector as generic

logger = logging.getLogger(__name__)

QBRIDGE_VLAN_NAME = "1.3.6.1.2.1.17.7.1.4.3.1.1"
QBRIDGE_VLAN_EGRESS = "1.3.6.1.2.1.17.7.1.4.3.1.2"
QBRIDGE_VLAN_UNTAGGED = "1.3.6.1.2.1.17.7.1.4.3.1.4"
QBRIDGE_PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"
QBRIDGE_FDB_ADDRESS = "1.3.6.1.2.1.17.7.1.2.2.1.1"
QBRIDGE_FDB_PORT = "1.3.6.1.2.1.17.7.1.2.2.1.2"
QBRIDGE_FDB_STATUS = "1.3.6.1.2.1.17.7.1.2.2.1.3"

BRIDGE_ADDRESS = "1.3.6.1.2.1.17.1.1.0"
BRIDGE_PORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"
STP_PRIORITY = "1.3.6.1.2.1.17.2.2.0"
STP_TOPOLOGY_CHANGES = "1.3.6.1.2.1.17.2.4.0"
STP_DESIGNATED_ROOT = "1.3.6.1.2.1.17.2.5.0"
STP_ROOT_PORT = "1.3.6.1.2.1.17.2.7.0"
STP_PORT_STATE = "1.3.6.1.2.1.17.2.15.1.3"
FDB_ADDRESS = "1.3.6.1.2.1.17.4.3.1.1"
FDB_PORT = "1.3.6.1.2.1.17.4.3.1.2"
FDB_STATUS = "1.3.6.1.2.1.17.4.3.1.3"

CISCO_VTP_VLAN_STATE = "1.3.6.1.4.1.9.9.46.1.3.1.1.2"
CISCO_VTP_VLAN_NAME = "1.3.6.1.4.1.9.9.46.1.3.1.1.4"
CISCO_VM_VLAN = "1.3.6.1.4.1.9.9.68.1.2.2.1.2"
CISCO_VM_PORT_STATUS = "1.3.6.1.4.1.9.9.68.1.2.2.1.3"

_VTP_STATES = {1: "active", 2: "suspended", 3: "mtuTooBig", 4: "shuttingDown"}
_STP_PORT_STATES = {
    1: "disabled",
    2: "blocking",
    3: "listening",
    4: "learning",
    5: "forwarding",
    6: "broken",
}
_FDB_LEARNED = 3


def decode_port_bitmap(value: Any) -> set[int]:
    """Decode a BRIDGE-MIB PortList into 1-based bridge port numbers."""
    raw = generic.octet_bytes(value)
    if not raw:
        return set()
    ports: set[int] = set()
    for byte_index, byte in enumerate(raw):
        for bit in range(8):
            if byte & (0x80 >> bit):
                ports.add(byte_index * 8 + bit + 1)
    return ports


def mac_text(value: Any) -> str | None:
    """Render a 6-octet MAC as ``aa:bb:cc:dd:ee:ff``; skip multicast."""
    raw = generic.octet_bytes(value)
    if not raw or len(raw) != 6 or raw == b"\x00" * 6 or raw[0] & 1:
        return None
    return ":".join(f"{octet:02x}" for octet in raw)


def _root_address(value: Any) -> str | None:
    raw = generic.octet_bytes(value)
    if not raw or len(raw) < 6:
        return None
    return ":".join(f"{octet:02x}" for octet in raw[-6:])


async def _walk(
    engine: Any, auth: Any, target: Any, oid: str, context: Any | None = None
) -> dict[str, Any]:
    try:
        return await generic.snmp_walk_raw(
            engine, auth, target, oid, context=context
        )
    except OSError as exc:
        logger.info("Layer 2 metric %s unavailable: %s", oid, type(exc).__name__)
        return {}


def _interface_names(table: dict[int, Any]) -> dict[int, str]:
    return {
        index: name
        for index, value in table.items()
        if (name := generic.text_value(value))
    }


async def _bridge_ports(
    engine: Any,
    auth: Any,
    target: Any,
    context: Any | None = None,
    if_auth: Any | None = None,
) -> dict[int, str]:
    if_indexes = await _walk(
        engine, auth, target, BRIDGE_PORT_IFINDEX, context
    )
    names: dict[int, str] = {}
    if not if_indexes:
        return names
    try:
        interfaces = await generic.snmp_walk(
            engine, if_auth or auth, target, generic.IF_NAME
        )
    except OSError:
        return names
    interface_names = _interface_names(interfaces)
    for suffix, value in if_indexes.items():
        try:
            bridge_port = int(suffix)
        except ValueError:
            continue
        if_index = generic.snmp_int(value)
        name = interface_names.get(if_index or 0)
        if name:
            names[bridge_port] = name
    return names


def _vlan_ids(table: dict[str, Any]) -> dict[int, Any]:
    found: dict[int, Any] = {}
    for suffix, value in table.items():
        try:
            vlan = int(suffix.rsplit(".", 1)[-1])
        except ValueError:
            continue
        if 1 <= vlan <= 4094:
            found[vlan] = value
    return found


async def poll_vlans(
    engine: Any, auth: Any, target: Any
) -> list[VlanData]:
    names = _vlan_ids(await _walk(engine, auth, target, QBRIDGE_VLAN_NAME))
    vtp_names = _vlan_ids(await _walk(engine, auth, target, CISCO_VTP_VLAN_NAME))
    vtp_states = _vlan_ids(await _walk(engine, auth, target, CISCO_VTP_VLAN_STATE))
    found: dict[int, VlanData] = {}
    for vlan in names:
        found[vlan] = VlanData(
            vlan_id=vlan, name=generic.text_value(names[vlan]), source="qbridge"
        )
    for vlan, value in vtp_names.items():
        state = generic.snmp_int(vtp_states.get(vlan))
        found[vlan] = VlanData(
            vlan_id=vlan,
            name=generic.text_value(value),
            status=_VTP_STATES.get(state or 1, "unknown"),
            source="vtp",
        )
    return sorted(found.values(), key=lambda vlan: vlan.vlan_id)


async def poll_membership(
    engine: Any, auth: Any, target: Any
) -> list[PortVlanData]:
    bridge_ports = await _bridge_ports(engine, auth, target)
    if not bridge_ports:
        return []
    egress = _vlan_ids(await _walk(engine, auth, target, QBRIDGE_VLAN_EGRESS))
    untagged = _vlan_ids(
        await _walk(engine, auth, target, QBRIDGE_VLAN_UNTAGGED)
    )
    pvids = await _walk(engine, auth, target, QBRIDGE_PVID)
    pvid_by_port = {
        int(suffix): generic.snmp_int(value)
        for suffix, value in pvids.items()
        if suffix.isdigit()
    }
    rows: list[PortVlanData] = []
    for vlan, bitmap in egress.items():
        tagged_excluded = decode_port_bitmap(untagged.get(vlan))
        for bridge_port in sorted(decode_port_bitmap(bitmap)):
            interface = bridge_ports.get(bridge_port)
            if interface is None:
                continue
            rows.append(
                PortVlanData(
                    vlan_id=vlan,
                    interface=interface,
                    tagged=bridge_port not in tagged_excluded,
                    pvid=pvid_by_port.get(bridge_port) == vlan,
                )
            )
    return rows


async def _cisco_access_ports(
    engine: Any, auth: Any, target: Any
) -> list[PortVlanData]:
    try:
        vlans = await generic.snmp_walk(engine, auth, target, CISCO_VM_VLAN)
        statuses = await generic.snmp_walk(
            engine, auth, target, CISCO_VM_PORT_STATUS
        )
        interfaces = _interface_names(
            await generic.snmp_walk(engine, auth, target, generic.IF_NAME)
        )
    except OSError as exc:
        logger.info(
            "CISCO-VLAN-MEMBERSHIP-MIB unavailable: %s", type(exc).__name__
        )
        return []
    rows: list[PortVlanData] = []
    for if_index, value in vlans.items():
        vlan = generic.snmp_int(value)
        if vlan is None or vlan < 1:
            continue
        status = generic.snmp_int(statuses.get(if_index))
        if status is not None and status != 1:
            continue
        interface = interfaces.get(if_index)
        if interface is None:
            continue
        rows.append(
            PortVlanData(vlan_id=vlan, interface=interface, tagged=False, pvid=True)
        )
    return rows


def _merge_ports(
    primary: list[PortVlanData], extra: list[PortVlanData]
) -> list[PortVlanData]:
    merged = {(row.interface, row.vlan_id): row for row in primary}
    for row in extra:
        merged.setdefault((row.interface, row.vlan_id), row)
    return sorted(merged.values(), key=lambda row: (row.vlan_id, row.interface))


def _parse_mac_index(suffix: str, *, with_vlan: bool) -> tuple[int, Any] | None:
    parts = suffix.split(".")
    width = 7 if with_vlan else 6
    if len(parts) < width:
        return None
    try:
        values = [int(part) for part in parts[-width:]]
    except ValueError:
        return None
    vlan = values[0] if with_vlan else 0
    octets = values[1:] if with_vlan else values
    if any(octet < 0 or octet > 255 for octet in octets):
        return None
    return vlan, bytes(octets)


async def poll_mac_table(
    engine: Any, auth: Any, target: Any
) -> list[MacData]:
    """Read dot1qTpFdbTable, falling back to the VLAN-less dot1dTpFdbTable."""
    addresses = await _walk(engine, auth, target, QBRIDGE_FDB_ADDRESS)
    ports = await _walk(engine, auth, target, QBRIDGE_FDB_PORT)
    statuses = await _walk(engine, auth, target, QBRIDGE_FDB_STATUS)
    bridge_ports = await _bridge_ports(engine, auth, target)
    rows: list[MacData] = []
    with_vlan = bool(addresses)
    if not with_vlan:
        addresses = await _walk(engine, auth, target, FDB_ADDRESS)
        ports = await _walk(engine, auth, target, FDB_PORT)
        statuses = await _walk(engine, auth, target, FDB_STATUS)
    for suffix in addresses:
        parsed = _parse_mac_index(suffix, with_vlan=with_vlan)
        if parsed is None:
            continue
        vlan, octets = parsed
        mac = mac_text(octets)
        if mac is None:
            continue
        bridge_port = generic.snmp_int(ports.get(suffix))
        status = generic.snmp_int(statuses.get(suffix))
        if status in {4, 5}:
            continue
        rows.append(
            MacData(
                vlan_id=vlan,
                mac=mac,
                interface=bridge_ports.get(bridge_port or 0),
                entry_type="dynamic" if status == _FDB_LEARNED else "other",
            )
        )
    return sorted(rows, key=lambda row: (row.vlan_id, row.mac))


async def _stp_scalars(
    engine: Any, auth: Any, target: Any, context: Any | None = None
) -> dict[str, Any]:
    try:
        return await generic.snmp_get(
            engine,
            auth,
            target,
            [
                BRIDGE_ADDRESS,
                STP_PRIORITY,
                STP_TOPOLOGY_CHANGES,
                STP_DESIGNATED_ROOT,
                STP_ROOT_PORT,
            ],
            context=context,
        )
    except OSError:
        return {}


async def poll_spanning_tree(
    engine: Any,
    auth: Any,
    target: Any,
    *,
    vlan_id: int = 0,
    context: Any | None = None,
    if_auth: Any | None = None,
) -> tuple[BridgeData | None, list[StpPortData]]:
    scalars = await _stp_scalars(engine, auth, target, context)
    bridge_address = mac_text(scalars.get(BRIDGE_ADDRESS))
    root_address = _root_address(scalars.get(STP_DESIGNATED_ROOT))
    bridge_ports = await _bridge_ports(engine, auth, target, context, if_auth)
    root_port = bridge_ports.get(generic.snmp_int(scalars.get(STP_ROOT_PORT)) or 0)
    states = await _walk(engine, auth, target, STP_PORT_STATE, context)
    ports: list[StpPortData] = []
    for suffix, value in states.items():
        try:
            bridge_port = int(suffix)
        except ValueError:
            continue
        interface = bridge_ports.get(bridge_port)
        if interface is None:
            continue
        code = generic.snmp_int(value)
        ports.append(
            StpPortData(
                vlan_id=vlan_id,
                interface=interface,
                state=_STP_PORT_STATES.get(code or 0, "unknown"),
                role="root" if interface == root_port else None,
            )
        )
    bridge = BridgeData(
        vlan_id=vlan_id,
        bridge_address=bridge_address,
        priority=generic.snmp_int(scalars.get(STP_PRIORITY)),
        root_address=root_address,
        root_port=root_port,
        is_root=bool(bridge_address and bridge_address == root_address),
        topology_changes=generic.snmp_int(scalars.get(STP_TOPOLOGY_CHANGES)) or 0,
    )
    return bridge, sorted(ports, key=lambda port: port.interface)


async def poll_layer2(engine: Any, auth: Any, target: Any) -> Layer2Result:
    """Standard Q-BRIDGE/BRIDGE walk that works for any manageable switch."""
    vlans = await poll_vlans(engine, auth, target)
    ports = _merge_ports(
        await poll_membership(engine, auth, target),
        await _cisco_access_ports(engine, auth, target),
    )
    macs = await poll_mac_table(engine, auth, target)
    bridge, stp_ports = await poll_spanning_tree(engine, auth, target)
    return Layer2Result(
        vlans=vlans,
        ports=ports,
        macs=macs,
        bridges=[bridge] if bridge else [],
        stp_ports=stp_ports,
    )


async def poll_vlan_bridge(
    engine: Any,
    auth: Any,
    target: Any,
    vlan_id: int,
    *,
    context: Any | None = None,
    if_auth: Any | None = None,
) -> tuple[list[MacData], BridgeData | None, list[StpPortData]]:
    """Walk BRIDGE-MIB inside one VLAN context (Cisco per-VLAN tables).

    ``if_auth`` is the plain community/credential used for IF-MIB, because a
    ``community@vlan`` community or a ``vlan-N`` context only exists for the
    bridge tables.
    """
    addresses = await _walk(engine, auth, target, FDB_ADDRESS, context)
    ports = await _walk(engine, auth, target, FDB_PORT, context)
    statuses = await _walk(engine, auth, target, FDB_STATUS, context)
    bridge_ports = await _bridge_ports(engine, auth, target, context, if_auth)
    macs: list[MacData] = []
    for suffix in addresses:
        parsed = _parse_mac_index(suffix, with_vlan=False)
        if parsed is None:
            continue
        _, octets = parsed
        mac = mac_text(octets)
        if mac is None:
            continue
        status = generic.snmp_int(statuses.get(suffix))
        if status in {4, 5}:
            continue
        macs.append(
            MacData(
                vlan_id=vlan_id,
                mac=mac,
                interface=bridge_ports.get(
                    generic.snmp_int(ports.get(suffix)) or 0
                ),
                entry_type="dynamic" if status == _FDB_LEARNED else "other",
            )
        )
    bridge, stp_ports = await poll_spanning_tree(
        engine, auth, target, vlan_id=vlan_id, context=context, if_auth=if_auth
    )
    return macs, bridge, stp_ports
