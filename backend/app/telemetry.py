"""Prometheus series published from poller results.

Counter values are the absolute SNMP counters, never deltas: ``rate()`` on the
Prometheus side detects resets.  A custom collector is used because the poller
knows the full label set from a database walk and the series disappear when a
device or interface goes away.
"""

from __future__ import annotations

import threading

from prometheus_client import REGISTRY
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric

_INTERFACE_LABELS = ("device", "interface", "site")
_DEVICE_LABELS = ("device", "site")

# Profile threshold keys and the gauges the worker exports for alert rules.
THRESHOLD_METRICS = {
    "latency_ms": "device_threshold_latency_ms",
    "packet_loss_percent": "device_threshold_packet_loss_percent",
    "cpu_percent": "device_threshold_cpu_percent",
    "memory_percent": "device_threshold_memory_percent",
    "temperature_celsius": "device_threshold_temperature_celsius",
    "utilization_ratio": "device_threshold_utilization_ratio",
    "traffic_drop_ratio": "device_threshold_traffic_drop_ratio",
}

_HELP = {
    "interface_in_octets_total": "Inbound octets reported by the device",
    "interface_out_octets_total": "Outbound octets reported by the device",
    "interface_in_errors_total": "Inbound errors reported by the device",
    "interface_out_errors_total": "Outbound errors reported by the device",
    "interface_in_discards_total": "Inbound discards reported by the device",
    "interface_out_discards_total": "Outbound discards reported by the device",
    "interface_in_crc_errors_total": "Inbound CRC/FCS errors reported by the device",
    "interface_oper_status": "IF-MIB operational status enum value",
    "interface_admin_status": "IF-MIB administrative status enum value",
    "interface_speed_bps": "Effective interface speed in bits per second",
    "snmp_up": "1 when the last SNMP poll succeeded, else 0",
    "device_uptime_seconds": "Device uptime in seconds",
    "device_cpu_usage_percent": "CPU utilization percentage (0-100)",
    "device_memory_used_bytes": "Used memory in bytes",
    "device_memory_total_bytes": "Total memory in bytes",
    "device_temperature_celsius": "Device temperature in degrees Celsius",
    "device_fan_status": "1 when all reported fans are normal, else 0",
    "device_power_supply_status": "1 when all power supplies are normal, else 0",
    "device_power_supplies_total": "Number of power supplies reported",
    "device_power_supplies_failed": "Power supplies reporting a failed state",
    "device_stack_members_total": "Stack members reported by CISCO-STACKWISE-MIB",
    "device_stack_master_id": "Member index currently acting as stack master",
    "device_stack_ready": "1 when every stack member is in the ready state, else 0",
    "device_stack_roles_ok": (
        "1 when every stack member has a master/member/standby role, else 0"
    ),
    "device_threshold_latency_ms": "Profile latency alert threshold in milliseconds",
    "device_threshold_packet_loss_percent": "Profile packet-loss alert threshold (%)",
    "device_threshold_cpu_percent": "Profile CPU alert threshold (%)",
    "device_threshold_memory_percent": "Profile memory alert threshold (%)",
    "device_threshold_temperature_celsius": "Profile temperature alert threshold (C)",
    "device_threshold_utilization_ratio": "Profile interface utilization threshold (0-1)",
    "device_threshold_traffic_drop_ratio": "Profile traffic-drop threshold (0-1)",
    "routing_ospf_neighbors_total": "OSPF neighbors reported by the device",
    "routing_ospf_neighbors_up": "OSPF neighbors in the full state",
    "routing_bgp_peers_total": "BGP peers reported by the device",
    "routing_bgp_peers_up": "BGP peers in the established state",
    "default_route_changes_total": "Observed default-gateway changes per device",
    "device_vlan_count": "VLANs reported by the device",
    "device_mac_entries": "Learned MAC addresses reported by the device",
    "device_stp_root_vlans": "VLAN instances where this device is the root bridge",
    "device_stp_topology_changes": "Sum of spanning-tree topology changes by VLAN",
    "stp_root_changes_total": "Observed spanning-tree root-bridge changes per device",
}

_InterfaceKey = tuple[str, str, str]
_DeviceKey = tuple[str, str]


class TelemetryStore:
    """Thread-safe store of the latest series values for one poller process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, dict[_InterfaceKey, float]] = {}
        self._interface_gauges: dict[str, dict[_InterfaceKey, float]] = {}
        self._device_gauges: dict[str, dict[_DeviceKey, float]] = {}
        self._device_counters: dict[str, dict[_DeviceKey, float]] = {}

    def set_interface_counter(
        self, name: str, device: str, interface: str, site: str, value: float
    ) -> None:
        with self._lock:
            self._counters.setdefault(name, {})[(device, interface, site)] = value

    def set_interface_gauge(
        self, name: str, device: str, interface: str, site: str, value: float
    ) -> None:
        with self._lock:
            self._interface_gauges.setdefault(name, {})[
                (device, interface, site)
            ] = value

    def set_device_gauge(self, name: str, device: str, site: str, value: float) -> None:
        with self._lock:
            self._device_gauges.setdefault(name, {})[(device, site)] = value

    def remove_device_gauge(self, name: str, device: str, site: str) -> None:
        with self._lock:
            series = self._device_gauges.get(name)
            if series is not None:
                series.pop((device, site), None)

    def inc_device_counter(self, name: str, device: str, site: str) -> None:
        with self._lock:
            series = self._device_counters.setdefault(name, {})
            key = (device, site)
            series[key] = series.get(key, 0.0) + 1.0

    def device_counters(self) -> dict[str, dict[_DeviceKey, float]]:
        with self._lock:
            return {
                name: dict(series)
                for name, series in self._device_counters.items()
            }

    def _interface_series(self) -> list[dict[_InterfaceKey, float]]:
        return [*self._counters.values(), *self._interface_gauges.values()]

    def remove_interface(self, device: str, interface: str, site: str) -> None:
        key = (device, interface, site)
        with self._lock:
            for series in self._interface_series():
                series.pop(key, None)

    def retain_interfaces(
        self, device: str, site: str, interfaces: set[str]
    ) -> None:
        """Drop series for interfaces that are no longer on the device."""
        with self._lock:
            for series in self._interface_series():
                for key in [
                    key for key in series if key[0] == device and key[2] == site
                ]:
                    if key[1] not in interfaces:
                        del series[key]

    def remove_device(self, device: str, site: str) -> None:
        with self._lock:
            for device_series in self._device_gauges.values():
                device_series.pop((device, site), None)
            for device_series in self._device_counters.values():
                device_series.pop((device, site), None)
            for series in self._interface_series():
                for key in [
                    key for key in series if key[0] == device and key[2] == site
                ]:
                    del series[key]

    def snapshot(
        self,
    ) -> tuple[
        dict[str, dict[_InterfaceKey, float]],
        dict[str, dict[_InterfaceKey, float]],
        dict[str, dict[_DeviceKey, float]],
    ]:
        with self._lock:
            return (
                {name: dict(series) for name, series in self._counters.items()},
                {
                    name: dict(series)
                    for name, series in self._interface_gauges.items()
                },
                {
                    name: dict(series) for name, series in self._device_gauges.items()
                },
            )


class TelemetryCollector:
    """Export the store as CounterMetricFamily/GaugeMetricFamily objects."""

    def __init__(self, store: TelemetryStore) -> None:
        self._store = store

    def collect(self) -> list[Metric]:
        counters, interface_gauges, device_gauges = self._store.snapshot()
        metrics: list[Metric] = []
        for name, counter_series in counters.items():
            counter_family = CounterMetricFamily(
                name, _HELP.get(name, name), labels=list(_INTERFACE_LABELS)
            )
            for (device, interface, site), value in counter_series.items():
                counter_family.add_metric([device, interface, site], value)
            metrics.append(counter_family)
        for name, gauge_series in interface_gauges.items():
            interface_family = GaugeMetricFamily(
                name, _HELP.get(name, name), labels=list(_INTERFACE_LABELS)
            )
            for (device, interface, site), value in gauge_series.items():
                interface_family.add_metric([device, interface, site], value)
            metrics.append(interface_family)
        for name, device_series in device_gauges.items():
            device_family = GaugeMetricFamily(
                name, _HELP.get(name, name), labels=list(_DEVICE_LABELS)
            )
            for (device, site), value in device_series.items():
                device_family.add_metric([device, site], value)
            metrics.append(device_family)
        for name, device_counter_series in self._store.device_counters().items():
            device_counter = CounterMetricFamily(
                name, _HELP.get(name, name), labels=list(_DEVICE_LABELS)
            )
            for (device, site), value in device_counter_series.items():
                device_counter.add_metric([device, site], value)
            metrics.append(device_counter)
        return metrics


telemetry = TelemetryStore()
REGISTRY.register(TelemetryCollector(telemetry))
