"""DB-driven ICMP poller.

Reads active, ping-enabled devices from PostgreSQL, pings each one on its own
`poll_interval_seconds`, caches `last_seen_at` on success, and publishes
Prometheus gauges for the API/Grafana to read.

Runs as its own process (`python -m app.worker`), so the API stays responsive
and can be scaled independently of polling.
"""

import asyncio
import logging
import math
import os
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

from arq import cron
from arq.connections import RedisSettings
from arq.worker import run_worker
from dotenv import load_dotenv
from prometheus_client import Gauge, start_http_server
from redis.asyncio import Redis
from sqlalchemy import Select, delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app import standalone
from app.collectors import get_collector, ssh
from app.collectors.base import (
    BridgeData,
    CollectionResult,
    Layer2Result,
    MacData,
    NeighborData,
    RouteEntry,
    RoutingNeighborState,
    StpPortData,
    VlanData,
)
from app.collectors.cisco.collector import (
    _merge_neighbors,
    poll_cdp_neighbors,
    poll_stack_members,
)
from app.collectors.generic_snmp import collector as generic_snmp
from app.collectors.layer2 import poll_layer2, poll_vlan_bridge
from app.collectors.profile_engine import ProfileResult, poll_profile
from app.collectors.routing import poll_routing
from app.db.session import SessionLocal
from app.models import (
    AlertEvent,
    CollectorType,
    CredentialType,
    Device,
    DeviceCheckType,
    DeviceNeighbor,
    DeviceSnapshot,
    MacEntry,
    NetworkInterface,
    RoutingNeighbor,
    RoutingRoute,
    RoutingSnapshot,
    StpBridge,
    StpPort,
    Vlan,
    VlanPort,
)
from app.models.credentials import SnmpAuthProtocol, SnmpPrivacyProtocol
from app.poll_metrics import (
    POLL_DURATION,
    POLL_JOB_FAILURES,
    POLL_MISSED,
    POLL_SCHEDULE_LAG,
    POLLS,
    WORKER_ACTIVE,
    WORKER_HEARTBEAT,
)
from app.profiles import (
    ProfileError,
    ResolvedProfile,
    get_registry,
    load_profiles,
    profile_signature,
)
from app.scheduling import is_late, release_key, release_lock, try_lock
from app.services import events
from app.services.credentials import decrypt_secret
from app.services.discovery import (
    claim_next_run,
    enqueue_due_runs,
    execute_run,
    recover_interrupted_runs,
)
from app.services.topology import (
    DEFAULT_STALE_AFTER_SECONDS,
    NEIGHBORS_KIND,
    record_collection_state,
    refresh_topology,
)
from app.telemetry import THRESHOLD_METRICS, telemetry

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)

ROUTING_KIND = "routing"
#: Route-table snapshots kept per device; older ones are pruned on save.
ROUTING_SNAPSHOT_RETENTION = 24
LAYER2_KIND = "layer2"
#: Per-VLAN BRIDGE-MIB walks are heavy; keep the last result for this long.
LAYER2_VLAN_WALK_INTERVAL_SECONDS = 300.0
LAYER2_MAX_VLAN_WALKS = 64
#: device id -> (monotonic seconds, per-VLAN walk results)
_LAYER2_VLAN_CACHE: dict[
    int,
    tuple[float, list[tuple[list[MacData], BridgeData | None, list[StpPortData]]]],
] = {}
_VLAN_WALK_REDIS: Redis | None = None

# Labels stay low-cardinality: name, site code, and the stable device UUID.
# `device` remains for dashboards; `device_id` keeps history stable on rename.
DEVICE_UP = Gauge(
    "device_up",
    "1 when the last configured device check succeeded, else 0",
    ("device", "site", "device_id"),
)
DEVICE_LATENCY_MS = Gauge(
    "device_latency_ms",
    "Average ICMP round-trip time in milliseconds",
    ("device", "site", "device_id"),
)
PACKET_LOSS_PERCENT = Gauge(
    "packet_loss_percent",
    "ICMP packet loss percentage (0-100)",
    ("device", "site", "device_id"),
)
PING_LATENCY = Gauge(
    "ping_latency_seconds",
    "Round-trip time in seconds of the last device check",
    ("device", "site", "device_id"),
)
PING_PACKET_LOSS = Gauge(
    "ping_packet_loss_ratio",
    "ICMP packet loss ratio (0-1) of the last poll",
    ("device", "site", "device_id"),
)
DEVICE_PARENT_INFO = Gauge(
    "device_parent_info",
    "Stable device identity and upstream metadata for alert inhibition (always 1)",
    ("device", "site", "device_id", "parent_device", "parent_device_id"),
)
MIKROTIK_DHCP_LEASES = Gauge(
    "mikrotik_dhcp_lease_count",
    "Number of DHCP leases",
    ("device", "site"),
)
MIKROTIK_ARP_ENTRIES = Gauge(
    "mikrotik_arp_entry_count",
    "Number of ARP entries",
    ("device", "site"),
)
MIKROTIK_WIRELESS_CLIENTS = Gauge(
    "mikrotik_wireless_client_count",
    "Wireless clients associated with an interface",
    ("device", "interface", "site"),
)
MIKROTIK_WIRELESS_SIGNAL_DBM = Gauge(
    "mikrotik_wireless_signal_strength_dbm",
    "Average wireless client signal strength in dBm",
    ("device", "interface", "site"),
)
DEVICE_NEIGHBOR_COUNT = Gauge(
    "device_neighbor_count",
    "Number of discovered topology adjacencies on the device",
    ("device", "site"),
)

# NaN marks "no latency sample" so range queries can leave a gap instead of
# carrying a stale value across an outage.
NO_SAMPLE = float("nan")

# Last published state, so Redis receives transitions rather than every poll.
_last_device_status: dict[int, bool] = {}
_parent_labels: dict[int, tuple[str, str]] = {}

DEFAULT_TICK_SECONDS = 5.0


@dataclass(frozen=True)
class PingResult:
    is_alive: bool
    avg_rtt: float  # seconds
    packet_loss: float  # ratio 0-1


Pinger = Callable[[str, int, float], Awaitable[PingResult]]


async def icmp_ping(
    address: str, count: int = 5, timeout: float = 2.0
) -> PingResult:
    """Ping an address `count` times, using the device's own settings."""
    from icmplib import async_ping

    result = await async_ping(address, count=count, timeout=timeout)
    return PingResult(
        is_alive=bool(result.is_alive),
        avg_rtt=float(result.avg_rtt) / 1000.0,
        packet_loss=float(result.packet_loss),
    )


async def snmp_check(
    address: str, port: int, community: str, *, timeout: float = 2.0
) -> PingResult:
    """Check SNMPv2c availability by reading sysUpTime."""
    import pysnmp.hlapi.v3arch.asyncio as hlapi

    engine = hlapi.SnmpEngine()
    started = time.perf_counter()
    try:
        target = await hlapi.UdpTransportTarget.create(
            (address, port), timeout=timeout, retries=0
        )
        indication, error_status, _, var_binds = await hlapi.get_cmd(
            engine,
            hlapi.CommunityData(community, mpModel=1),
            target,
            hlapi.ContextData(),
            hlapi.ObjectType(hlapi.ObjectIdentity("1.3.6.1.2.1.1.3.0")),
        )
    finally:
        engine.close_dispatcher()
    if indication or error_status or not var_binds:
        raise OSError("SNMP availability check failed")
    return PingResult(
        is_alive=True,
        avg_rtt=time.perf_counter() - started,
        packet_loss=0.0,
    )


async def _snmp_profile_check(device: Device) -> PingResult:
    import pysnmp.hlapi.v3arch.asyncio as hlapi

    profile = device.credential_profile
    if profile is None:
        raise RuntimeError("SNMP device has no credential profile")
    engine = hlapi.SnmpEngine()
    started = time.perf_counter()
    try:
        target = await hlapi.UdpTransportTarget.create(
            (str(device.mgmt_ip), profile.port),
            timeout=device.ping_timeout_seconds,
            retries=0,
        )
        indication, error_status, _, var_binds = await hlapi.get_cmd(
            engine,
            _snmp_auth(profile),
            target,
            hlapi.ContextData(),
            hlapi.ObjectType(hlapi.ObjectIdentity("1.3.6.1.2.1.1.3.0")),
        )
    finally:
        engine.close_dispatcher()
    if indication or error_status or not var_binds:
        raise OSError("SNMP availability check failed")
    return PingResult(
        is_alive=True,
        avg_rtt=time.perf_counter() - started,
        packet_loss=0.0,
    )


def _snmp_auth(profile: Any) -> Any:
    import pysnmp.hlapi.v3arch.asyncio as hlapi

    if profile.credential_type == CredentialType.SNMP_V2C:
        return hlapi.CommunityData(decrypt_secret(profile.secret_ciphertext), mpModel=1)
    if profile.credential_type != CredentialType.SNMP_V3 or not profile.username:
        raise RuntimeError("unsupported SNMP credential profile")

    auth_protocols = {
        SnmpAuthProtocol.SHA: hlapi.usmHMACSHAAuthProtocol,
        SnmpAuthProtocol.SHA256: hlapi.usmHMAC192SHA256AuthProtocol,
    }
    privacy_protocols = {
        SnmpPrivacyProtocol.NONE: hlapi.usmNoPrivProtocol,
        SnmpPrivacyProtocol.AES128: hlapi.usmAesCfb128Protocol,
    }
    auth_secret = decrypt_secret(profile.secret_ciphertext)
    privacy_secret = (
        decrypt_secret(profile.privacy_secret_ciphertext)
        if profile.privacy_secret_ciphertext
        else None
    )
    return hlapi.UsmUserData(
        profile.username,
        authKey=auth_secret,
        privKey=privacy_secret,
        authProtocol=auth_protocols[profile.auth_protocol],
        privProtocol=privacy_protocols[profile.privacy_protocol],
    )


def _snmp_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


_SNMP_CREDENTIAL_TYPES = {CredentialType.SNMP_V2C, CredentialType.SNMP_V3}

_COUNTER_LABELS = {
    "in_octets": "interface_in_octets_total",
    "out_octets": "interface_out_octets_total",
    "in_errors": "interface_in_errors_total",
    "out_errors": "interface_out_errors_total",
    "in_discards": "interface_in_discards_total",
    "out_discards": "interface_out_discards_total",
    "crc_errors": "interface_in_crc_errors_total",
}

_HEALTH_GAUGES = {
    "cpu_usage_percent": "device_cpu_usage_percent",
    "memory_used_bytes": "device_memory_used_bytes",
    "memory_total_bytes": "device_memory_total_bytes",
    "disk_used_bytes": "device_disk_used_bytes",
    "disk_total_bytes": "device_disk_total_bytes",
    "temperature_celsius": "device_temperature_celsius",
    "voltage_volts": "device_voltage_volts",
    "fan_speed_rpm": "device_fan_speed_rpm",
    "fans_ok": "device_fan_status",
    "power_supplies_ok": "device_power_supply_status",
    "power_supplies_total": "device_power_supplies_total",
    "power_supplies_failed": "device_power_supplies_failed",
}

_INTERFACE_MANAGED_LABELS = {
    "interface_admin_status",
    "interface_oper_status",
    "interface_speed_bps",
    *_COUNTER_LABELS.values(),
}


def _is_snmp_device(device: Device) -> bool:
    credential = device.credential_profile
    return (
        device.check_type is DeviceCheckType.SNMP
        and credential is not None
        and credential.credential_type in _SNMP_CREDENTIAL_TYPES
    )


def _device_profile(device: Device) -> ResolvedProfile:
    registry = get_registry()
    if device.profile:
        profile = registry.get(device.profile)
        if profile is not None:
            return profile
    return registry.baseline


async def collect_telemetry(device: Device) -> CollectionResult | ProfileResult:
    """Collect one poll using the collector requested by the device profile."""
    profile = _device_profile(device)
    if profile.collector != "snmp":
        return await get_collector(profile.collector).collect(device)
    if not _is_snmp_device(device):
        return await get_collector(device.collector).collect(device)

    try:
        retries = int(profile.scalar_flag("snmp_retries", 0))
    except (TypeError, ValueError):
        retries = 0
    engine, auth, target = await generic_snmp.open_target(
        device,
        timeout=profile.scalar_flag("snmp_timeout_seconds", 2.0),
        retries=max(0, retries),
    )
    try:
        result = await poll_profile(
            engine, auth, target, profile, device_name=device.name
        )
        if profile.routing:
            routes, routing_neighbors = await poll_routing(engine, auth, target)
            result.routes = routes
            result.routing_neighbors = routing_neighbors
        if profile.switching:
            layer2 = await poll_layer2(engine, auth, target)
            if profile.per_vlan_walk and layer2.vlans:
                for macs, per_vlan_bridge, stp_ports in (
                    await _vlan_walk_results(
                        device, engine, target, layer2.vlans, profile
                    )
                ):
                    layer2.macs.extend(macs)
                    if per_vlan_bridge is not None:
                        layer2.bridges.append(per_vlan_bridge)
                    layer2.stp_ports.extend(stp_ports)
                layer2.macs = list(
                    {
                        (mac.vlan_id, mac.mac): mac for mac in layer2.macs
                    }.values()
                )
                layer2.bridges = list(
                    {bridge.vlan_id: bridge for bridge in layer2.bridges}.values()
                )
                layer2.stp_ports = list(
                    {
                        (port.vlan_id, port.interface): port
                        for port in layer2.stp_ports
                    }.values()
                )
            result.layer2 = layer2
        if device.collector is CollectorType.CISCO:
            try:
                cdp = await poll_cdp_neighbors(engine, auth, target)
                result.neighbors = _merge_neighbors([*result.neighbors, *cdp])
                stack = await poll_stack_members(engine, auth, target, device.name)
                if stack:
                    result.snapshots["stack_members"] = stack
            except OSError as exc:
                logger.info(
                    "Cisco extras unavailable for %s: %s",
                    device.name,
                    type(exc).__name__,
                )
        if profile.ssh.enabled:
            try:
                outputs = await ssh.run_commands(device, profile.ssh)
            except Exception as exc:  # noqa: BLE001 - SSH must not fail SNMP polling
                logger.info(
                    "SSH collection unavailable for %s: %s",
                    device.name,
                    type(exc).__name__,
                )
            else:
                result.snapshots.update(ssh.snapshots(outputs))
                extras = ssh.missing_interface_neighbors(
                    result.neighbors, ssh.neighbors_from_outputs(outputs)
                )
                if extras:
                    result.neighbors = _merge_neighbors(
                        [*result.neighbors, *extras]
                    )
    finally:
        engine.close_dispatcher()
    return result


def _publish_snmp_up(device: Device, value: int) -> None:
    telemetry.set_device_gauge(
        "snmp_up", device.name, device.site.code, float(value)
    )


def _clear_device_health(device: Device) -> None:
    for label in _HEALTH_GAUGES.values():
        telemetry.remove_device_gauge(label, device.name, device.site.code)


def _publish_device_telemetry(
    device: Device, result: CollectionResult | ProfileResult
) -> None:
    site = device.site.code
    if result.system is not None and result.system.uptime_seconds is not None:
        telemetry.set_device_gauge(
            "device_uptime_seconds",
            device.name,
            site,
            float(result.system.uptime_seconds),
        )
    if isinstance(result, ProfileResult):
        for label, value in result.device_series.items():
            telemetry.set_device_gauge(label, device.name, site, value)
    stack_members = result.snapshots.get("stack_members") or []
    master = next(
        (
            member.get("member")
            for member in stack_members
            if member.get("role") == "master"
        ),
        None,
    )
    if master is not None:
        telemetry.set_device_gauge(
            "device_stack_master_id", device.name, site, float(master)
        )
    else:
        telemetry.remove_device_gauge("device_stack_master_id", device.name, site)
    _clear_device_health(device)
    if result.health is None:
        return
    for field, label in _HEALTH_GAUGES.items():
        value = getattr(result.health, field)
        if value is None:
            continue
        telemetry.set_device_gauge(label, device.name, site, float(value))


async def save_interface_telemetry(
    session: AsyncSession,
    device: Device,
    interfaces: dict[int, dict[str, Any]],
    *,
    series: dict[int, dict[str, float]] | None = None,
    kinds: dict[str, str] | None = None,
) -> None:
    from sqlalchemy import select

    existing_rows = await session.scalars(
        select(NetworkInterface).where(NetworkInterface.device_id == device.id)
    )
    existing = {row.if_index: row for row in existing_rows}
    now = datetime.now(UTC)
    site = device.site.code
    series = series or {}
    kinds = kinds or {}
    interface_changes: list[dict[str, Any]] = []
    current_names: set[str] = set()
    for walk_index, data in interfaces.items():
        name = str(data["name"])
        row = existing.get(walk_index)
        if row is None or row.name != name:
            moved = next((item for item in existing.values() if item.name == name), None)
            if moved is not None:
                row = moved
        is_new = row is None
        previous_oper = row.oper_status if row is not None else None
        previous_admin = row.admin_status if row is not None else None
        if row is None:
            row = NetworkInterface(
                device_id=device.id, if_index=walk_index, name=name
            )
            session.add(row)
        elif row.name != name:
            telemetry.remove_interface(device.name, row.name, site)
        row.name = name[:255] or f"if{walk_index}"
        current_names.add(row.name)
        description = data.get("description", data.get("alias"))
        row.description = str(description)[:255] if description else None
        row.admin_status = _snmp_int(data.get("admin"))
        row.oper_status = _snmp_int(data.get("oper"))
        speed_bps = _snmp_int(data.get("speed_bps"))
        if speed_bps is None:
            speed_mbps = _snmp_int(data.get("speed"))
            speed_bps = speed_mbps * 1_000_000 if speed_mbps else None
        row.speed_bps = speed_bps if speed_bps and speed_bps > 0 else None
        if not is_new and (
            previous_oper != row.oper_status or previous_admin != row.admin_status
        ):
            interface_changes.append(
                {
                    "device": device.name,
                    "device_id": str(device.public_id),
                    "site": site,
                    "interface": row.name,
                    "admin_status": row.admin_status,
                    "oper_status": row.oper_status,
                    "up": row.oper_status == 1,
                }
            )
        telemetry.set_interface_gauge(
            "interface_admin_status",
            device.name,
            row.name,
            site,
            float(row.admin_status) if row.admin_status is not None else NO_SAMPLE,
        )
        telemetry.set_interface_gauge(
            "interface_oper_status",
            device.name,
            row.name,
            site,
            float(row.oper_status) if row.oper_status is not None else NO_SAMPLE,
        )
        effective_speed = row.speed_override_bps or row.speed_bps
        telemetry.set_interface_gauge(
            "interface_speed_bps",
            device.name,
            row.name,
            site,
            float(effective_speed) if effective_speed else NO_SAMPLE,
        )
        for field, label in _COUNTER_LABELS.items():
            value = _snmp_int(data.get(field))
            if value is None:
                continue
            telemetry.set_interface_counter(
                label, device.name, row.name, site, float(value)
            )
            setattr(row, f"last_{field}", value)
        for label, series_value in series.get(walk_index, {}).items():
            if label in _INTERFACE_MANAGED_LABELS:
                continue
            if kinds.get(label) == "counter":
                telemetry.set_interface_counter(
                    label, device.name, row.name, site, series_value
                )
            else:
                telemetry.set_interface_gauge(
                    label, device.name, row.name, site, series_value
                )
        row.last_polled_at = now
    for row in existing.values():
        if row.name not in current_names:
            telemetry.remove_interface(device.name, row.name, site)
            await session.delete(row)
    telemetry.retain_interfaces(device.name, site, current_names)
    await session.commit()
    for change in interface_changes:
        await events.publish_event("interface_status", change)


async def save_device_snapshots(
    session: AsyncSession,
    device: Device,
    snapshots: dict[str, list[dict[str, Any]]],
) -> None:
    now = datetime.now(UTC)
    for snapshot_type, payload in snapshots.items():
        row = await session.scalar(
            select(DeviceSnapshot).where(
                DeviceSnapshot.device_id == device.id,
                DeviceSnapshot.snapshot_type == snapshot_type,
            )
        )
        if row is None:
            row = DeviceSnapshot(
                device_id=device.id,
                snapshot_type=snapshot_type,
                payload=payload,
                captured_at=now,
            )
            session.add(row)
        else:
            row.payload = payload
            row.captured_at = now


async def save_routeros_snapshots(
    session: AsyncSession,
    device: Device,
    snapshots: dict[str, list[dict[str, Any]]],
) -> None:
    """Backward-compatible wrapper for the generalised snapshot saver."""
    await save_device_snapshots(session, device, snapshots)


async def save_neighbors(
    session: AsyncSession,
    device: Device,
    neighbors: list[NeighborData],
) -> None:
    """Upsert discovered adjacencies and drop stale entries."""
    now = datetime.now(UTC)
    existing_rows = await session.scalars(
        select(DeviceNeighbor).where(DeviceNeighbor.device_id == device.id)
    )
    existing = {
        (
            row.protocol,
            row.local_interface,
            row.remote_device or "",
            row.remote_interface or "",
        ): row
        for row in existing_rows
    }
    seen: set[tuple[str, str, str, str]] = set()
    for neighbor in neighbors:
        key = (
            neighbor.protocol,
            neighbor.local_interface,
            neighbor.remote_device or "",
            neighbor.remote_interface or "",
        )
        seen.add(key)
        row = existing.get(key)
        if row is None:
            row = DeviceNeighbor(
                device_id=device.id,
                protocol=neighbor.protocol,
                local_interface=neighbor.local_interface,
                remote_device=neighbor.remote_device,
                remote_interface=neighbor.remote_interface,
                remote_platform=neighbor.remote_platform,
                remote_address=neighbor.remote_address,
                remote_mac=neighbor.remote_mac,
                capabilities=neighbor.capabilities,
                first_seen_at=now,
                last_seen_at=now,
            )
            session.add(row)
        else:
            row.remote_platform = neighbor.remote_platform
            row.remote_address = neighbor.remote_address
            row.remote_mac = neighbor.remote_mac
            row.capabilities = neighbor.capabilities
            row.last_seen_at = now
    for existing_key, row in existing.items():
        if existing_key not in seen:
            await session.delete(row)


async def save_routing(
    session: AsyncSession,
    device: Device,
    routes: list[RouteEntry],
    neighbors: list[RoutingNeighborState],
    *,
    now: datetime | None = None,
) -> None:
    """Store a route snapshot, upsert adjacencies, and flag gateway changes."""
    moment = now or datetime.now(UTC)
    site = device.site.code
    default = next(
        (route for route in routes if route.is_default and route.next_hop), None
    )
    gateway = default.next_hop if default else None
    previous = await session.scalar(
        select(RoutingSnapshot)
        .where(RoutingSnapshot.device_id == device.id)
        .order_by(RoutingSnapshot.id.desc())
        .limit(1)
    )
    if (
        previous is not None
        and previous.default_gateway != gateway
        and gateway is not None
    ):
        telemetry.inc_device_counter(
            "default_route_changes_total", device.name, site
        )
        session.add(
            AlertEvent(
                fingerprint=f"default-route:{device.id}",
                alertname="DefaultRouteChanged",
                device_id=device.id,
                device_name=device.name,
                site=site,
                severity="warning",
                status="firing",
                starts_at=moment,
                last_received_at=moment,
                summary=f"{device.name} default route changed to {gateway}",
                description=(
                    "Previous gateway: " + (previous.default_gateway or "none")
                ),
                labels={"device": device.name, "site": site, "gateway": gateway},
                annotations={"previous_gateway": previous.default_gateway or ""},
                raw={},
            )
        )
        await events.publish_event(
            "default_route_changed",
            {
                "device": device.name,
                "site": site,
                "gateway": gateway,
                "previous_gateway": previous.default_gateway,
            },
        )

    snapshot = RoutingSnapshot(
        device_id=device.id,
        captured_at=moment,
        route_count=len(routes),
        default_gateway=gateway,
        default_interface=default.out_interface if default else None,
    )
    session.add(snapshot)
    await session.flush()
    session.add_all(
        [
            RoutingRoute(
                snapshot_id=snapshot.id,
                destination=route.destination[:64],
                prefix_length=route.prefix_length,
                next_hop=route.next_hop,
                out_interface=(
                    route.out_interface[:128] if route.out_interface else None
                ),
                protocol=route.protocol,
                metric=route.metric,
                is_default=route.is_default,
            )
            for route in routes
        ]
    )
    stale_snapshot_ids = await session.scalars(
        select(RoutingSnapshot.id)
        .where(RoutingSnapshot.device_id == device.id)
        .order_by(RoutingSnapshot.id.desc())
        .offset(ROUTING_SNAPSHOT_RETENTION)
    )
    expired = list(stale_snapshot_ids)
    if expired:
        await session.execute(
            delete(RoutingSnapshot).where(RoutingSnapshot.id.in_(expired))
        )

    existing = {
        (row.protocol, row.neighbor_id): row
        for row in await session.scalars(
            select(RoutingNeighbor).where(RoutingNeighbor.device_id == device.id)
        )
    }
    seen: set[tuple[str, str]] = set()
    for neighbor in neighbors:
        key = (neighbor.protocol, neighbor.neighbor_id[:64])
        seen.add(key)
        row = existing.get(key)
        if row is None:
            row = RoutingNeighbor(
                device_id=device.id,
                protocol=neighbor.protocol,
                neighbor_id=neighbor.neighbor_id[:64],
                state=neighbor.state,
                state_code=neighbor.state_code,
                area=neighbor.area,
                remote_as=neighbor.remote_as,
                up=neighbor.up,
                first_seen_at=moment,
                last_seen_at=moment,
            )
            session.add(row)
        else:
            row.state = neighbor.state
            row.state_code = neighbor.state_code
            row.area = neighbor.area
            row.remote_as = neighbor.remote_as
            row.up = neighbor.up
            row.last_seen_at = moment
    for existing_key, row in existing.items():
        if existing_key not in seen:
            await session.delete(row)

    for protocol, total_label, up_label in (
        ("ospf", "routing_ospf_neighbors_total", "routing_ospf_neighbors_up"),
        ("bgp", "routing_bgp_peers_total", "routing_bgp_peers_up"),
    ):
        reported = [item for item in neighbors if item.protocol == protocol]
        telemetry.set_device_gauge(
            total_label, device.name, site, float(len(reported))
        )
        telemetry.set_device_gauge(
            up_label, device.name, site, float(sum(1 for item in reported if item.up))
        )


async def _vlan_walk_results(
    device: Device,
    engine: Any,
    target: Any,
    vlans: list[VlanData],
    profile: ResolvedProfile,
) -> list[tuple[list[MacData], BridgeData | None, list[StpPortData]]]:
    """Walk Cisco per-VLAN BRIDGE-MIB instances, cached between polls."""
    moment = time.monotonic()
    interval = profile.scalar_flag(
        "vlan_walk_interval_seconds", LAYER2_VLAN_WALK_INTERVAL_SECONDS
    )
    cached = _LAYER2_VLAN_CACHE.get(device.id)
    if cached is not None and moment - cached[0] < interval:
        return cached[1]
    global _VLAN_WALK_REDIS
    if standalone.is_standalone():
        # No Redis in a single-PC install: the in-process guard replaces the
        # cross-worker one and keeps the same cadence.
        if not standalone.local_locks.acquire(
            f"polls:vlan-walk:{device.id}", interval
        ):
            return []
    else:
        if _VLAN_WALK_REDIS is None:
            _VLAN_WALK_REDIS = Redis.from_url(
                os.getenv("REDIS_URL", "redis://localhost:6379/0"),
                decode_responses=True,
            )
        allowed = await _VLAN_WALK_REDIS.set(
            f"polls:vlan-walk:{device.id}",
            str(moment),
            nx=True,
            ex=max(1, int(interval)),
        )
        if not allowed:
            # Worker replicas share this Redis guard. If another worker performed
            # the walk, skip this cycle instead of hammering the switch again.
            return []
    limit = int(profile.scalar_flag("max_vlan_walks", LAYER2_MAX_VLAN_WALKS))
    wanted = sorted(
        {vlan.vlan_id for vlan in vlans if vlan.status == "active"}
    )[: max(0, limit)]
    results: list[tuple[list[MacData], BridgeData | None, list[StpPortData]]] = []
    for vlan_id in wanted:
        try:
            auth, context = generic_snmp.vlan_auth(device, vlan_id)
            results.append(
                await poll_vlan_bridge(
                    engine,
                    auth,
                    target,
                    vlan_id,
                    context=context,
                    if_auth=generic_snmp.auth_for_device(device),
                )
            )
        except (OSError, RuntimeError) as exc:
            logger.info(
                "VLAN %s walk failed for %s: %s",
                vlan_id,
                device.name,
                type(exc).__name__,
            )
            break
    _LAYER2_VLAN_CACHE[device.id] = (moment, results)
    return results


async def save_layer2(
    session: AsyncSession,
    device: Device,
    layer2: Layer2Result,
    *,
    now: datetime | None = None,
) -> None:
    """Store VLANs, membership, MAC entries and spanning tree for one device."""
    moment = now or datetime.now(UTC)
    site = device.site.code

    if layer2.vlans:
        existing_vlans = {
            row.vlan_id: row
            for row in await session.scalars(
                select(Vlan).where(Vlan.device_id == device.id)
            )
        }
        seen_vlans: set[int] = set()
        for vlan in layer2.vlans:
            seen_vlans.add(vlan.vlan_id)
            vlan_row = existing_vlans.get(vlan.vlan_id)
            if vlan_row is None:
                session.add(
                    Vlan(
                        device_id=device.id,
                        vlan_id=vlan.vlan_id,
                        name=vlan.name,
                        status=vlan.status,
                        source=vlan.source,
                    )
                )
            else:
                vlan_row.name = vlan.name
                vlan_row.status = vlan.status
                vlan_row.source = vlan.source
        for vlan_id, stale_vlan in existing_vlans.items():
            if vlan_id not in seen_vlans:
                await session.delete(stale_vlan)

    if layer2.ports:
        existing_ports = {
            (row.interface, row.vlan_id): row
            for row in await session.scalars(
                select(VlanPort).where(VlanPort.device_id == device.id)
            )
        }
        seen_ports: set[tuple[str, int]] = set()
        for port in layer2.ports:
            port_key = (port.interface, port.vlan_id)
            seen_ports.add(port_key)
            port_row = existing_ports.get(port_key)
            if port_row is None:
                session.add(
                    VlanPort(
                        device_id=device.id,
                        interface=port.interface,
                        vlan_id=port.vlan_id,
                        tagged=port.tagged,
                        pvid=port.pvid,
                    )
                )
            else:
                port_row.tagged = port.tagged
                port_row.pvid = port.pvid
        for port_key, stale_port in existing_ports.items():
            if port_key not in seen_ports:
                await session.delete(stale_port)

    if layer2.macs:
        existing_macs = {
            (row.vlan_id, row.mac): row
            for row in await session.scalars(
                select(MacEntry).where(MacEntry.device_id == device.id)
            )
        }
        seen_macs: set[tuple[int, str]] = set()
        for mac in layer2.macs:
            mac_key = (mac.vlan_id, mac.mac)
            seen_macs.add(mac_key)
            mac_row = existing_macs.get(mac_key)
            if mac_row is None:
                session.add(
                    MacEntry(
                        device_id=device.id,
                        vlan_id=mac.vlan_id,
                        mac=mac.mac,
                        interface=mac.interface,
                        entry_type=mac.entry_type,
                        first_seen_at=moment,
                        last_seen_at=moment,
                    )
                )
            else:
                mac_row.interface = mac.interface
                mac_row.entry_type = mac.entry_type
                mac_row.last_seen_at = moment
        for mac_key, stale_mac in existing_macs.items():
            if mac_key not in seen_macs:
                await session.delete(stale_mac)

    if layer2.bridges:
        previous = {
            row.vlan_id: row
            for row in await session.scalars(
                select(StpBridge).where(StpBridge.device_id == device.id)
            )
        }
        previous_roots = {
            vlan for vlan, row in previous.items() if row.is_root
        }
        current_roots = {
            bridge.vlan_id for bridge in layer2.bridges if bridge.is_root
        }
        if previous and previous_roots != current_roots:
            telemetry.inc_device_counter(
                "stp_root_changes_total", device.name, site
            )
            session.add(
                AlertEvent(
                    fingerprint=f"stp-root:{device.id}",
                    alertname="StpRootBridgeChanged",
                    device_id=device.id,
                    device_name=device.name,
                    site=site,
                    severity="warning",
                    status="firing",
                    starts_at=moment,
                    last_received_at=moment,
                    summary=f"{device.name} spanning-tree root bridge changed",
                    description=(
                        "Root VLANs: "
                        + (",".join(str(vlan) for vlan in sorted(current_roots)) or "none")
                    ),
                    labels={"device": device.name, "site": site},
                    annotations={
                        "previous_root_vlans": ",".join(
                            str(vlan) for vlan in sorted(previous_roots)
                        )
                    },
                    raw={},
                )
            )
            await events.publish_event(
                "stp_root_changed",
                {
                    "device": device.name,
                    "site": site,
                    "root_vlans": sorted(current_roots),
                },
            )
        seen_bridges: set[int] = set()
        for bridge in layer2.bridges:
            seen_bridges.add(bridge.vlan_id)
            bridge_row = previous.get(bridge.vlan_id)
            if bridge_row is None:
                session.add(
                    StpBridge(
                        device_id=device.id,
                        vlan_id=bridge.vlan_id,
                        bridge_address=bridge.bridge_address,
                        priority=bridge.priority,
                        root_address=bridge.root_address,
                        root_port=bridge.root_port,
                        is_root=bridge.is_root,
                        topology_changes=bridge.topology_changes,
                        captured_at=moment,
                    )
                )
            else:
                bridge_row.bridge_address = bridge.bridge_address
                bridge_row.priority = bridge.priority
                bridge_row.root_address = bridge.root_address
                bridge_row.root_port = bridge.root_port
                bridge_row.is_root = bridge.is_root
                bridge_row.topology_changes = bridge.topology_changes
                bridge_row.captured_at = moment
        for vlan_id, stale_bridge in previous.items():
            if vlan_id not in seen_bridges:
                await session.delete(stale_bridge)

    if layer2.stp_ports:
        existing_stp = {
            (row.vlan_id, row.interface): row
            for row in await session.scalars(
                select(StpPort).where(StpPort.device_id == device.id)
            )
        }
        seen_stp: set[tuple[int, str]] = set()
        for stp_port in layer2.stp_ports:
            stp_key = (stp_port.vlan_id, stp_port.interface)
            seen_stp.add(stp_key)
            stp_row = existing_stp.get(stp_key)
            if stp_row is None:
                session.add(
                    StpPort(
                        device_id=device.id,
                        vlan_id=stp_port.vlan_id,
                        interface=stp_port.interface,
                        state=stp_port.state,
                        role=stp_port.role,
                    )
                )
            else:
                stp_row.state = stp_port.state
                stp_row.role = stp_port.role
        for stp_key, stale_stp in existing_stp.items():
            if stp_key not in seen_stp:
                await session.delete(stale_stp)

    if layer2.vlans:
        telemetry.set_device_gauge(
            "device_vlan_count", device.name, site, float(len(layer2.vlans))
        )
    if layer2.macs:
        telemetry.set_device_gauge(
            "device_mac_entries", device.name, site, float(len(layer2.macs))
        )
    if layer2.bridges:
        telemetry.set_device_gauge(
            "device_stp_root_vlans",
            device.name,
            site,
            float(sum(1 for bridge in layer2.bridges if bridge.is_root)),
        )
        telemetry.set_device_gauge(
            "device_stp_topology_changes",
            device.name,
            site,
            float(sum(bridge.topology_changes for bridge in layer2.bridges)),
        )


async def routeros_api_check(
    address: str,
    port: int,
    username: str,
    password: str,
    *,
    verify_tls: bool,
) -> PingResult:
    """Check RouterOS REST API availability, falling back to the v6 binary API."""
    started = time.perf_counter()
    from app.collectors.mikrotik import probe_routeros_api

    await probe_routeros_api(
        address,
        port,
        username,
        password,
        verify_tls=verify_tls,
    )
    return PingResult(
        is_alive=True,
        avg_rtt=time.perf_counter() - started,
        packet_loss=0.0,
    )


async def restconf_check(device: Device) -> PingResult:
    """Check Cisco IOS-XE RESTCONF availability."""
    from app.collectors.cisco.restconf import probe_restconf

    elapsed = await probe_restconf(device)
    return PingResult(is_alive=True, avg_rtt=elapsed, packet_loss=0.0)


async def configured_check(device: Device) -> PingResult:
    profile = device.credential_profile
    if profile is None:
        raise RuntimeError("device check requires a credential profile")
    secret = decrypt_secret(profile.secret_ciphertext)
    if (
        device.check_type == DeviceCheckType.SNMP
        and profile.credential_type == CredentialType.SNMP_V2C
    ):
        return await snmp_check(
            str(device.mgmt_ip),
            profile.port,
            secret,
            timeout=device.ping_timeout_seconds,
        )
    if (
        device.check_type == DeviceCheckType.SNMP
        and profile.credential_type == CredentialType.SNMP_V3
    ):
        return await _snmp_profile_check(device)
    if (
        device.check_type == DeviceCheckType.ROUTEROS_API
        and profile.credential_type == CredentialType.ROUTEROS_API
        and profile.username
    ):
        return await routeros_api_check(
            str(device.mgmt_ip),
            profile.port,
            profile.username,
            secret,
            verify_tls=profile.verify_tls,
        )
    if (
        device.check_type == DeviceCheckType.RESTCONF
        and profile.credential_type is CredentialType.CISCO_RESTCONF
    ):
        return await restconf_check(device)
    raise RuntimeError("credential profile type does not match device check type")


def _poll_target_query() -> Select[Device]:
    return (
        select(Device)
        .where(Device.is_active.is_(True))
        .options(
            selectinload(Device.site),
            selectinload(Device.credential_profile),
            selectinload(Device.ssh_credential_profile),
            selectinload(Device.parent),
        )
        .order_by(Device.id)
    )


async def list_poll_targets(session: AsyncSession) -> list[Device]:
    """Active devices with their sites and check credentials eagerly loaded."""
    return list(await session.scalars(_poll_target_query()))


async def list_poll_schedule(
    session: AsyncSession,
) -> list[tuple[int, int]]:
    """Active device ids and intervals, without loading relationships."""
    rows = await session.execute(
        select(Device.id, Device.poll_interval_seconds)
        .where(Device.is_active.is_(True))
        .order_by(Device.id)
    )
    return [(row.id, row.poll_interval_seconds) for row in rows]


def _publish_parent_info(device: Device) -> None:
    """Expose the upstream device for Prometheus label joins and inhibition."""
    parent = device.__dict__.get("parent")
    parent_name = parent.name if parent is not None else ""
    parent_id = str(parent.public_id) if parent is not None else ""
    previous = _parent_labels.get(device.id)
    if previous is not None and previous != (parent_name, parent_id):
        DEVICE_PARENT_INFO.remove(
            device.name,
            device.site.code,
            str(device.public_id),
            previous[0],
            previous[1],
        )
    DEVICE_PARENT_INFO.labels(
        device.name,
        device.site.code,
        str(device.public_id),
        parent_name,
        parent_id,
    ).set(1)
    _parent_labels[device.id] = (parent_name, parent_id)


def _publish_thresholds(device: Device) -> None:
    profile = _device_profile(device)
    for key, metric in THRESHOLD_METRICS.items():
        value = profile.thresholds.get(key)
        if value is not None:
            telemetry.set_device_gauge(metric, device.name, device.site.code, value)


def _publish(device: Device, result: PingResult) -> None:
    labels = (device.name, device.site.code, str(device.public_id))
    _publish_thresholds(device)
    DEVICE_UP.labels(*labels).set(1 if result.is_alive else 0)
    if result.is_alive:
        latency = result.avg_rtt if math.isfinite(result.avg_rtt) else NO_SAMPLE
        PING_LATENCY.labels(*labels).set(latency)
        PING_PACKET_LOSS.labels(*labels).set(result.packet_loss)
        DEVICE_LATENCY_MS.labels(*labels).set(
            latency * 1000 if math.isfinite(latency) else NO_SAMPLE
        )
        PACKET_LOSS_PERCENT.labels(*labels).set(result.packet_loss * 100)
    else:
        PING_LATENCY.labels(*labels).set(NO_SAMPLE)
        PING_PACKET_LOSS.labels(*labels).set(1.0)
        DEVICE_LATENCY_MS.labels(*labels).set(NO_SAMPLE)
        PACKET_LOSS_PERCENT.labels(*labels).set(100)
    _publish_parent_info(device)


_HEALTH_EVENT_FIELDS = (
    "cpu_usage_percent",
    "memory_used_bytes",
    "memory_total_bytes",
    "disk_used_bytes",
    "disk_total_bytes",
    "temperature_celsius",
    "voltage_volts",
    "fan_speed_rpm",
    "fans_ok",
    "power_supplies_ok",
    "power_supplies_total",
    "power_supplies_failed",
)


async def _publish_device_health(device: Device) -> None:
    """Publish the latest SNMP health gauges so open dashboards update live."""
    values = {field: getattr(device, field) for field in _HEALTH_EVENT_FIELDS}
    if all(value is None for value in values.values()):
        return
    await events.publish_event(
        "device_health",
        {
            "device": device.name,
            "device_id": str(device.public_id),
            "site": device.site.code,
            "uptime_seconds": device.uptime_seconds,
            **values,
        },
    )


async def _publish_device_status(device: Device, result: PingResult) -> None:
    previous = _last_device_status.get(device.id)
    _last_device_status[device.id] = result.is_alive
    if previous is not None and previous == result.is_alive:
        return
    from app import standalone

    if standalone.is_standalone():
        from app.services.local_alerts import record_device_status

        await record_device_status(device, result.is_alive)
    await events.publish_event(
        "device_status",
        {
            "device": device.name,
            "device_id": str(device.public_id),
            "site": device.site.code,
            "up": result.is_alive,
            "latency_ms": (
                round(result.avg_rtt * 1000, 2)
                if result.is_alive and math.isfinite(result.avg_rtt)
                else None
            ),
            "packet_loss_percent": round(result.packet_loss * 100, 2),
        },
    )


async def poll_device(
    session: AsyncSession,
    device: Device,
    pinger: Pinger = icmp_ping,
    *,
    now: datetime | None = None,
) -> PingResult:
    """Run one configured check, update metrics and `last_seen_at`."""
    try:
        if device.check_type == DeviceCheckType.PING_ONLY:
            result = await pinger(
                str(device.mgmt_ip),
                device.ping_count,
                device.ping_timeout_seconds,
            )
        else:
            result = await configured_check(device)
    except Exception as exc:  # noqa: BLE001 - one bad device must not stop the cycle
        logger.warning(
            "Device check error for %s (%s): %s",
            device.name,
            device.mgmt_ip,
            type(exc).__name__,
        )
        result = PingResult(is_alive=False, avg_rtt=NO_SAMPLE, packet_loss=1.0)

    _publish(device, result)
    snmp_device = _is_snmp_device(device)
    if snmp_device:
        _publish_snmp_up(device, 1 if result.is_alive else 0)

    if result.is_alive:
        device.last_seen_at = now or datetime.now(UTC)
        if device.check_type != DeviceCheckType.PING_ONLY:
            try:
                collected = await collect_telemetry(device)
                if collected.system is not None:
                    device.snmp_system_name = collected.system.name
                    device.snmp_system_description = collected.system.description
                    device.uptime_seconds = collected.system.uptime_seconds
                if collected.health is not None:
                    for field in collected.health.model_fields:
                        setattr(device, field, getattr(collected.health, field))
                if collected.snapshots:
                    await save_device_snapshots(
                        session, device, collected.snapshots
                    )
                if collected.interfaces:
                    if isinstance(collected, ProfileResult):
                        await save_interface_telemetry(
                            session,
                            device,
                            collected.interfaces,
                            series=collected.interface_series,
                            kinds=collected.interface_kinds,
                        )
                    else:
                        await save_interface_telemetry(
                            session, device, collected.interfaces
                        )
                await save_neighbors(session, device, collected.neighbors)
                await record_collection_state(
                    session, device.id, NEIGHBORS_KIND
                )
                if collected.routes or collected.routing_neighbors:
                    await save_routing(
                        session,
                        device,
                        collected.routes,
                        collected.routing_neighbors,
                    )
                    await record_collection_state(
                        session, device.id, ROUTING_KIND
                    )
                if collected.layer2 is not None and (
                    collected.layer2.vlans
                    or collected.layer2.ports
                    or collected.layer2.macs
                    or collected.layer2.bridges
                    or collected.layer2.stp_ports
                ):
                    await save_layer2(session, device, collected.layer2)
                    await record_collection_state(
                        session, device.id, LAYER2_KIND
                    )
                DEVICE_NEIGHBOR_COUNT.labels(
                    device.name, device.site.code
                ).set(len(collected.neighbors))
                _publish_device_telemetry(device, collected)
                if snmp_device:
                    _publish_snmp_up(device, 1)
                if device.collector is CollectorType.MIKROTIK:
                    MIKROTIK_DHCP_LEASES.labels(
                        device.name, device.site.code
                    ).set(
                        device.dhcp_lease_count
                        if device.dhcp_lease_count is not None
                        else NO_SAMPLE
                    )
                    MIKROTIK_ARP_ENTRIES.labels(
                        device.name, device.site.code
                    ).set(
                        device.arp_entry_count
                        if device.arp_entry_count is not None
                        else NO_SAMPLE
                    )
            except Exception as exc:  # noqa: BLE001 - telemetry must not stop polling
                if snmp_device:
                    # Publish before rollback: rollback expires the loaded site.
                    _publish_snmp_up(device, 0)
                    _clear_device_health(device)
                name = device.name
                device_id = device.id
                await session.rollback()
                await record_collection_state(
                    session,
                    device_id,
                    NEIGHBORS_KIND,
                    error=type(exc).__name__,
                )
                logger.warning(
                    "SNMP telemetry error for %s: %s",
                    name,
                    type(exc).__name__,
                )
                device.last_seen_at = now or datetime.now(UTC)
                await session.commit()
                await session.refresh(device, attribute_names=["site"])
        await session.commit()
        logger.debug(
            "Device check ok: %s rtt=%.1f ms loss=%.0f%%",
            device.name,
            result.avg_rtt * 1000,
            result.packet_loss * 100,
        )
    else:
        logger.info("Device check failed: %s (%s)", device.name, device.mgmt_ip)

    await _publish_device_status(device, result)
    if result.is_alive and device.check_type != DeviceCheckType.PING_ONLY:
        await _publish_device_health(device)
    await events.publish_event(
        "device_metrics",
        {
            "device": device.name,
            "device_id": str(device.public_id),
            "site": device.site.code,
            "up": result.is_alive,
        },
    )
    return result


async def poll_device_by_id(
    session_factory: async_sessionmaker[AsyncSession],
    device_id: int,
    pinger: Pinger = icmp_ping,
    *,
    now: datetime | None = None,
) -> None:
    """Load one device in its own session and poll it.

    Runs as its own task so a slow device only ever occupies its own slot.
    """
    try:
        async with session_factory() as session:
            device = await session.scalar(
                _poll_target_query().where(Device.id == device_id)
            )
            if device is None:
                return
            await poll_device(session, device, pinger, now=now)
    except Exception:
        logger.exception("Poll task failed for device id %s", device_id)


async def due_device_ids(
    session_factory: async_sessionmaker[AsyncSession],
    last_polled: dict[int, float],
    *,
    now_monotonic: float | None = None,
    exclude: set[int] | None = None,
) -> list[int]:
    """Claim and return the devices whose interval elapsed.

    Claiming happens here, before any polling starts, so a later tick never
    double-schedules the same device. `exclude` skips tasks still in flight.
    """
    current = time.monotonic() if now_monotonic is None else now_monotonic
    exclude = exclude or set()

    async with session_factory() as session:
        schedule = await list_poll_schedule(session)

    due = [
        device_id
        for device_id, interval in schedule
        if device_id not in exclude
        and (
            (previous := last_polled.get(device_id)) is None
            or current - previous >= interval
        )
    ]
    for device_id in due:
        last_polled[device_id] = current
    return due


async def poll_due_devices(
    session_factory: async_sessionmaker[AsyncSession],
    pinger: Pinger = icmp_ping,
    *,
    last_polled: dict[int, float] | None = None,
    now_monotonic: float | None = None,
    now: datetime | None = None,
    max_concurrency: int | None = None,
) -> list[int]:
    """Poll every due device concurrently and wait for them. Returns the ids.

    Used by tests and one-shot runs; `run_poller` schedules the same tasks
    without waiting so a hanging device cannot hold the tick loop.
    """
    last_polled = {} if last_polled is None else last_polled
    due = await due_device_ids(
        session_factory, last_polled, now_monotonic=now_monotonic
    )
    if not due:
        return []

    semaphore = asyncio.Semaphore(max_concurrency or _poll_concurrency())

    async def poll_one(device_id: int) -> None:
        async with semaphore:
            await poll_device_by_id(
                session_factory, device_id, pinger, now=now
            )

    await asyncio.gather(*(poll_one(device_id) for device_id in due))
    return due


def _poll_concurrency() -> int:
    try:
        value = int(os.getenv("WORKER_MAX_CONCURRENCY", "10"))
    except ValueError:
        return 10
    return max(1, value)


def _topology_settings() -> tuple[float, float]:
    """Return ``(refresh_seconds, stale_after_seconds)`` for topology links."""

    def number(name: str, default: float) -> float:
        try:
            return max(1.0, float(os.getenv(name, str(default))))
        except ValueError:
            return default

    return (
        number("TOPOLOGY_REFRESH_SECONDS", 300.0),
        number("TOPOLOGY_STALE_SECONDS", DEFAULT_STALE_AFTER_SECONDS),
    )


async def run_poller(
    *,
    tick_seconds: float | None = None,
    pinger: Pinger = icmp_ping,
    session_factory: async_sessionmaker[AsyncSession] = SessionLocal,
) -> None:
    """Poll forever, checking for newly added devices every tick.

    Device checks run as background tasks, so one unreachable device with a
    long timeout never delays a healthy one or the tick cadence.
    """
    tick = tick_seconds or float(
        os.getenv("WORKER_TICK_SECONDS", str(DEFAULT_TICK_SECONDS))
    )
    last_polled: dict[int, float] = {}
    in_flight: dict[int, asyncio.Task[None]] = {}
    semaphore = asyncio.Semaphore(_poll_concurrency())
    last_profile_signature = profile_signature()
    logger.info("Poller started (tick=%.1fs)", tick)

    try:
        recovered = await recover_interrupted_runs(session_factory)
    except Exception:
        logger.exception("Discovery recovery failed")
    else:
        if recovered:
            logger.warning(
                "Marked %d interrupted discovery run(s) as failed", recovered
            )
    discovery_task: asyncio.Task[None] | None = None
    topology_interval, topology_stale = _topology_settings()
    last_topology_refresh = 0.0
    topology_task: asyncio.Task[None] | None = None

    async def poll_one(device_id: int) -> None:
        async with semaphore:
            await poll_device_by_id(session_factory, device_id, pinger)

    async def refresh_topology_task() -> None:
        result = await refresh_topology(
            session_factory, stale_after_seconds=topology_stale
        )
        logger.info(
            "Topology refresh: %d link(s), %d active, %d unresolved, %d stale",
            result.links,
            result.active,
            result.unresolved,
            result.stale,
        )

    while True:
        current_signature = profile_signature()
        if current_signature != last_profile_signature:
            try:
                load_profiles()
                logger.info("Reloaded device profiles after file change")
            except ProfileError:
                logger.exception(
                    "Profile reload failed; keeping the previous valid registry"
                )
            last_profile_signature = current_signature
        try:
            for device_id, task in list(in_flight.items()):
                if not task.done():
                    continue
                in_flight.pop(device_id)
                if task.cancelled():
                    continue
                if (error := task.exception()) is not None:
                    logger.error(
                        "Poll task failed for device id %s: %s",
                        device_id,
                        type(error).__name__,
                    )
            due = await due_device_ids(
                session_factory,
                last_polled,
                exclude=set(in_flight),
            )
            for device_id in due:
                in_flight[device_id] = asyncio.create_task(poll_one(device_id))
            if due:
                logger.info("Scheduled %d device check(s): %s", len(due), due)
            if discovery_task is not None and discovery_task.done():
                if not discovery_task.cancelled():
                    error = discovery_task.exception()
                    if error is not None:
                        logger.error(
                            "Discovery task failed: %s", type(error).__name__
                        )
                discovery_task = None
            if discovery_task is None:
                queued = await enqueue_due_runs(session_factory)
                if queued:
                    logger.info("Queued discovery run(s): %s", queued)
                run_id = await claim_next_run(session_factory)
                if run_id is not None:
                    logger.info("Starting discovery run %s", run_id)
                    discovery_task = asyncio.create_task(
                        execute_run(session_factory, run_id)
                    )
            if topology_task is not None and topology_task.done():
                if not topology_task.cancelled():
                    error = topology_task.exception()
                    if error is not None:
                        logger.error(
                            "Topology refresh failed: %s", type(error).__name__
                        )
                topology_task = None
            if (
                topology_task is None
                and time.monotonic() - last_topology_refresh >= topology_interval
            ):
                last_topology_refresh = time.monotonic()
                topology_task = asyncio.create_task(refresh_topology_task())
        except Exception:  # keep the worker alive across DB/network blips
            logger.exception("Poll cycle failed")
        await asyncio.sleep(tick)


def _poll_lock_ttl() -> int:
    """Lock lifetime: longer than the job timeout so an overlap cannot happen."""
    try:
        return max(30, int(os.getenv("POLL_LOCK_TTL_SECONDS", "330")))
    except ValueError:
        return 330


async def poll_device_job(
    ctx: dict[str, Any], device_id: int, due_at: float, interval: int
) -> None:
    """Poll one device. Every device is its own job, so it only delays itself."""
    started = time.time()
    profile = "unknown"
    collector = "unknown"
    redis = ctx["redis"]
    token = str(ctx.get("job_id") or f"{device_id}:{due_at}")

    try:
        async with SessionLocal() as session:
            device = await session.scalar(
                _poll_target_query().where(Device.id == device_id)
            )
            if device is None:
                return
            profile = _device_profile(device).name
            collector = str(getattr(device.collector, "value", device.collector))

            POLL_SCHEDULE_LAG.labels(profile=profile).observe(
                max(0.0, started - float(due_at))
            )
            if is_late(float(due_at), started, int(interval)):
                POLL_MISSED.labels(profile=profile, reason="late").inc()

            if not await try_lock(
                redis, device_id, token, ttl_seconds=_poll_lock_ttl()
            ):
                # A previous poll for this device is still running.
                POLL_MISSED.labels(profile=profile, reason="lock").inc()
                return

            WORKER_ACTIVE.inc()
            try:
                with POLL_DURATION.labels(
                    profile=profile, collector=collector
                ).time():
                    await poll_device(session, device, icmp_ping)
                POLLS.labels(
                    profile=profile, collector=collector, result="ok"
                ).inc()
            except Exception:
                await session.rollback()
                POLLS.labels(
                    profile=profile, collector=collector, result="error"
                ).inc()
                POLL_JOB_FAILURES.labels(function="poll").inc()
                logger.exception("Poll job failed for device id %s", device_id)
            finally:
                WORKER_ACTIVE.dec()
                await release_lock(redis, device_id, token)
    except Exception:
        POLLS.labels(
            profile=profile, collector=collector, result="error"
        ).inc()
        POLL_JOB_FAILURES.labels(function="poll").inc()
        logger.exception("Poll job crashed for device id %s", device_id)


async def discovery_job(ctx: dict[str, Any]) -> None:
    """Run at most one discovery sweep at a time across all workers."""
    redis = ctx["redis"]
    token = uuid4().hex
    if not await redis.set("discovery:run-lock", token, nx=True, ex=3600):
        return
    try:
        await enqueue_due_runs(SessionLocal)
        run_id = await claim_next_run(SessionLocal)
        if run_id is not None:
            logger.info("Starting discovery run %s", run_id)
            await execute_run(SessionLocal, run_id)
    finally:
        await release_key(redis, "discovery:run-lock", token)


async def topology_job(ctx: dict[str, Any]) -> None:
    _, stale = _topology_settings()
    result = await refresh_topology(
        SessionLocal, stale_after_seconds=stale
    )
    logger.info(
        "Topology refresh: %d link(s), %d active, %d unresolved, %d stale",
        result.links,
        result.active,
        result.unresolved,
        result.stale,
    )


async def reload_profiles_job(ctx: dict[str, Any]) -> None:
    signature = profile_signature()
    if signature == ctx.get("profile_signature"):
        return
    try:
        load_profiles()
    except ProfileError:
        logger.exception("Profile reload failed; keeping the previous registry")
        return
    ctx["profile_signature"] = signature
    logger.info("Reloaded device profiles after file change")


async def _heartbeat_loop() -> None:
    while True:
        WORKER_HEARTBEAT.set(time.time())
        await asyncio.sleep(5.0)


async def worker_startup(ctx: dict[Any, Any]) -> None:
    load_profiles()
    ctx["profile_signature"] = profile_signature()
    ctx["heartbeat_task"] = asyncio.create_task(_heartbeat_loop())
    WORKER_HEARTBEAT.set(time.time())
    try:
        recovered = await recover_interrupted_runs(SessionLocal)
    except Exception:
        logger.exception("Discovery recovery failed")
    else:
        if recovered:
            logger.warning(
                "Marked %d interrupted discovery run(s) as failed", recovered
            )


async def worker_shutdown(ctx: dict[Any, Any]) -> None:
    task = ctx.get("heartbeat_task")
    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    if _VLAN_WALK_REDIS is not None:
        await _VLAN_WALK_REDIS.aclose()


class WorkerSettings:
    """arq worker settings; scale with ``docker compose up --scale``."""

    functions = [poll_device_job, discovery_job, topology_job]  # noqa: RUF012
    cron_jobs = [  # noqa: RUF012
        cron(reload_profiles_job, minute=set(range(60)))
    ]
    redis_settings = RedisSettings.from_dsn(
        os.getenv("REDIS_URL", "redis://localhost:6379/0")
    )
    max_jobs = _poll_concurrency()
    job_timeout = int(os.getenv("WORKER_JOB_TIMEOUT_SECONDS", "300"))
    job_completion_wait = 30
    max_tries = 1
    keep_result = 0
    health_check_interval = 30
    on_startup = worker_startup
    on_shutdown = worker_shutdown


def main() -> None:
    try:
        load_profiles()
    except ProfileError as exc:
        raise SystemExit(f"profile configuration error: {exc}") from exc
    port = int(os.getenv("WORKER_METRICS_PORT", "9101"))
    start_http_server(port)
    logger.info("Worker metrics listening on :%d", port)
    run_worker(cast(Any, WorkerSettings))


if __name__ == "__main__":
    main()
