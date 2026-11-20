"""Profile-driven SNMP polling.

The profile decides which OIDs are read, how tables are aggregated, and which
Prometheus metric each value feeds.  Typed ``SystemInfo``/``HealthData`` values
are produced from the same samples so the rest of the application keeps its
stable contract.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.collectors.base import (
    HealthData,
    Layer2Result,
    NeighborData,
    RouteEntry,
    RoutingNeighborState,
    SystemInfo,
)
from app.collectors.generic_snmp import collector as generic
from app.profiles.schema import ProfileMetric, ResolvedProfile

logger = logging.getLogger(__name__)

_INTERFACE_FIELDS = {
    "if_name": "name",
    "if_description": "description",
    "if_admin_status": "admin",
    "if_oper_status": "oper",
    "if_high_speed": "speed_bps",
    "if_hc_in_octets": "in_octets",
    "if_hc_out_octets": "out_octets",
    "if_in_errors": "in_errors",
    "if_out_errors": "out_errors",
    "if_in_discards": "in_discards",
    "if_out_discards": "out_discards",
    "if_crc_errors": "crc_errors",
}

_HEALTH_LABELS = {
    "device_cpu_usage_percent": "cpu_usage_percent",
    "device_memory_total_bytes": "memory_total_bytes",
    "device_memory_used_bytes": "memory_used_bytes",
    "device_disk_total_bytes": "disk_total_bytes",
    "device_disk_used_bytes": "disk_used_bytes",
    "device_temperature_celsius": "temperature_celsius",
    "device_voltage_volts": "voltage_volts",
    "device_fan_speed_rpm": "fan_speed_rpm",
    "device_fan_status": "fans_ok",
    "device_power_supply_status": "power_supplies_ok",
    "device_power_supplies_total": "power_supplies_total",
    "device_power_supplies_failed": "power_supplies_failed",
}

_BOOL_HEALTH_FIELDS = {"fans_ok", "power_supplies_ok"}


@dataclass
class ProfileResult:
    system: SystemInfo
    interfaces: dict[int, dict[str, Any]] = field(default_factory=dict)
    interface_series: dict[int, dict[str, float]] = field(default_factory=dict)
    interface_kinds: dict[str, str] = field(default_factory=dict)
    health: HealthData = field(default_factory=HealthData)
    device_series: dict[str, float] = field(default_factory=dict)
    device_kinds: dict[str, str] = field(default_factory=dict)
    neighbors: list[NeighborData] = field(default_factory=list)
    snapshots: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    routes: list[RouteEntry] = field(default_factory=list)
    routing_neighbors: list[RoutingNeighborState] = field(default_factory=list)
    layer2: Layer2Result | None = None
    per_vlan_walk: bool = False


def _is_text(metric: ProfileMetric) -> bool:
    return metric.unit in {"text", "oid", "index"}


def _matches(value: Any, accepted: list[str]) -> bool:
    if not accepted:
        return True
    text = generic.text_value(value)
    number = generic.snmp_int(value)
    return (text is not None and text in accepted) or (
        number is not None and str(number) in accepted
    )


def _present(value: Any, metric: ProfileMetric) -> bool:
    number = generic.snmp_int(value)
    return not (number is not None and number in metric.absent_values)


def _aggregate(values: list[float], metric: ProfileMetric) -> float | None:
    if metric.aggregate == "ok":
        if not values:
            return None
        return 1.0 if all(value in metric.ok_values for value in values) else 0.0
    if metric.aggregate == "count_present":
        return float(len(values))
    if metric.aggregate == "count_failed":
        return float(sum(value not in metric.ok_values for value in values))
    if not values:
        return None
    if metric.aggregate == "first":
        return values[0]
    if metric.aggregate == "sum":
        return sum(values)
    if metric.aggregate == "max":
        return max(values)
    if metric.aggregate == "min":
        return min(values)
    if metric.aggregate == "mean":
        return sum(values) / len(values)
    return float(len(values))


async def _walk_metric(
    engine: Any, auth: Any, target: Any, metric: ProfileMetric
) -> dict[int, Any]:
    oids = ([metric.oid] if metric.oid else []) + metric.fallbacks
    for oid in oids:
        table = await generic.snmp_walk(engine, auth, target, oid)
        if table:
            return table
    return {}


async def _scalar_metric(
    engine: Any, auth: Any, target: Any, metric: ProfileMetric
) -> Any:
    oids = ([metric.oid] if metric.oid else []) + metric.fallbacks
    for oid in oids:
        try:
            values = await generic.snmp_get(engine, auth, target, [oid])
        except OSError:
            continue
        if oid in values:
            return values[oid]
    return None


def _numeric(value: Any, metric: ProfileMetric) -> float | None:
    number = generic.snmp_number(value)
    return number * metric.scale if number is not None else None


async def _system_info(
    engine: Any, auth: Any, target: Any, profile: ResolvedProfile
) -> SystemInfo:
    values: dict[str, Any] = {}
    for key, metric in profile.metrics.items():
        if metric.scope != "system":
            continue
        value = (
            await _walk_metric(engine, auth, target, metric)
            if metric.table
            else await _scalar_metric(engine, auth, target, metric)
        )
        values[key] = value

    if not values:
        return await generic.poll_system(engine, auth, target)

    def text(key: str) -> str | None:
        value = values.get(key)
        if isinstance(value, dict):
            value = next(iter(value.values()), None)
        return generic.text_value(value)

    def number(key: str) -> float | None:
        metric = profile.metrics[key]
        value = values.get(key)
        if isinstance(value, dict):
            value = next(iter(value.values()), None)
        return _numeric(value, metric)

    uptime = number("system_uptime") if "system_uptime" in values else None
    return SystemInfo(
        name=text("system_name"),
        description=text("system_description"),
        uptime_seconds=int(uptime) if uptime is not None else None,
    )


async def _interface_values(
    engine: Any, auth: Any, target: Any, profile: ResolvedProfile
) -> tuple[
    dict[int, dict[str, Any]],
    dict[int, dict[str, float]],
    dict[str, str],
]:
    tables: dict[str, dict[int, Any]] = {}
    for key, metric in profile.metrics.items():
        if metric.scope != "interface" or not metric.table:
            continue
        try:
            tables[key] = await _walk_metric(engine, auth, target, metric)
        except OSError as exc:
            if key == "if_name":
                raise
            logger.info("Interface metric %s unavailable: %s", key, type(exc).__name__)
            tables[key] = {}

    if not tables.get("if_name") and not tables.get("if_description"):
        return {}, {}, {}

    indexes = set(tables.get("if_name", {})) | set(tables.get("if_description", {}))
    interfaces: dict[int, dict[str, Any]] = {}
    series: dict[int, dict[str, float]] = {}
    kinds: dict[str, str] = {}
    for index in indexes:
        name = generic.text_value(tables.get("if_name", {}).get(index))
        description = generic.text_value(
            tables.get("if_description", {}).get(index)
        )
        name = name or description
        if not name:
            continue
        row: dict[str, Any] = {
            "name": name[:255],
            "description": description[:255] if description else None,
            "admin": None,
            "oper": None,
            "speed_bps": None,
            "in_octets": None,
            "out_octets": None,
            "in_errors": None,
            "out_errors": None,
            "in_discards": None,
            "out_discards": None,
            "crc_errors": None,
        }
        values: dict[str, float] = {}
        for key, metric in profile.metrics.items():
            if metric.scope != "interface" or not metric.table:
                continue
            raw = tables.get(key, {}).get(index)
            if raw is None:
                continue
            field = _INTERFACE_FIELDS.get(key)
            if field is None:
                continue
            if key in {"if_name", "if_description"}:
                continue
            number = _numeric(raw, metric)
            if number is None:
                continue
            if key == "if_high_speed" and number <= 0:
                row[field] = None
            else:
                row[field] = int(number)
            if metric.export:
                values[metric.label] = number
                kinds[metric.label] = metric.kind
        interfaces[index] = row
        series[index] = values
    return interfaces, series, kinds


async def _health_values(
    engine: Any, auth: Any, target: Any, profile: ResolvedProfile
) -> tuple[HealthData, dict[str, float], dict[str, str]]:
    raw_tables: dict[str, dict[int, Any]] = {}
    scalars: dict[str, Any] = {}
    computed: dict[str, float | None] = {}
    base: list[tuple[str, ProfileMetric]] = []
    derived: list[tuple[str, ProfileMetric]] = []

    for key, metric in profile.metrics.items():
        if metric.scope != "health":
            continue
        if metric.sources:
            derived.append((key, metric))
            continue
        base.append((key, metric))
        try:
            if metric.table:
                raw_tables[key] = await _walk_metric(
                    engine, auth, target, metric
                )
            else:
                scalars[key] = await _scalar_metric(
                    engine, auth, target, metric
                )
        except OSError as exc:
            logger.info(
                "Health metric %s unavailable: %s", key, type(exc).__name__
            )
            raw_tables[key] = {}
            scalars[key] = None

    for key, metric in base:
        if metric.table:
            table = raw_tables.get(key, {})
            allowed = set(table)
            if metric.filter_metric:
                filter_table = raw_tables.get(metric.filter_metric, {})
                allowed &= {
                    index
                    for index, value in filter_table.items()
                    if _matches(value, metric.filter_values)
                }
            factor = raw_tables.get(metric.multiply_by or "", {})
            values: list[float] = []
            for index in sorted(allowed):
                raw = table.get(index)
                if raw is None or not _present(raw, metric):
                    continue
                number = _numeric(raw, metric)
                if number is None:
                    continue
                if metric.multiply_by:
                    multiplier = generic.snmp_number(factor.get(index))
                    if multiplier is None:
                        continue
                    number *= multiplier
                values.append(number)
            computed[key] = _aggregate(values, metric)
        else:
            raw = scalars.get(key)
            computed[key] = (
                _numeric(raw, metric)
                if raw is not None and _present(raw, metric)
                else None
            )

    for key, metric in derived:
        source_values = [
            computed.get(source) for source in metric.sources
        ]
        if any(value is None for value in source_values):
            computed[key] = None
            continue
        numbers = [float(value) for value in source_values if value is not None]
        if metric.operation == "difference":
            computed[key] = max(numbers[0] - sum(numbers[1:]), 0.0)
        else:
            computed[key] = sum(numbers)

    fallback = await generic.poll_standard_health(
        engine, auth, target, profile.name
    )
    updates: dict[str, Any] = {}
    device_series: dict[str, float] = {}
    kinds: dict[str, str] = {}
    for key, metric in (*base, *derived):
        value = computed.get(key)
        if value is None:
            continue
        field_name = _HEALTH_LABELS.get(metric.label)
        if field_name is not None:
            updates[field_name] = (
                bool(round(value)) if field_name in _BOOL_HEALTH_FIELDS else value
            )
        if metric.export:
            device_series[metric.label] = value
            kinds[metric.label] = metric.kind
    health = fallback.model_copy(update=updates) if updates else fallback
    return health, device_series, kinds


async def poll_profile(
    engine: Any,
    auth: Any,
    target: Any,
    profile: ResolvedProfile,
    *,
    device_name: str,
) -> ProfileResult:
    """Poll system, interface, and health metrics described by ``profile``."""
    system = await _system_info(engine, auth, target, profile)
    interfaces, interface_series, interface_kinds = await _interface_values(
        engine, auth, target, profile
    )
    health, device_series, device_kinds = await _health_values(
        engine, auth, target, profile
    )

    neighbors: list[NeighborData] = []
    if profile.scalar_flag("lldp", 0) >= 1:
        try:
            neighbors = await generic.poll_lldp_neighbors(engine, auth, target)
        except OSError as exc:
            logger.info(
                "LLDP unavailable for %s: %s", device_name, type(exc).__name__
            )

    return ProfileResult(
        system=system,
        interfaces=interfaces,
        interface_series=interface_series,
        interface_kinds=interface_kinds,
        health=health,
        device_series=device_series,
        device_kinds=device_kinds,
        neighbors=neighbors,
        per_vlan_walk=profile.per_vlan_walk,
    )
