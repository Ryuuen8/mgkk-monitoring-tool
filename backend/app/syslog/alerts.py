"""Translate stored Cisco syslog events into Alertmanager alerts."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.models import Device
from app.syslog.parsers import (
    EVENT_FAN_FAILURE,
    EVENT_FAN_RESTORED,
    EVENT_LINK_DOWN,
    EVENT_LINK_UP,
    EVENT_POWER_REDUNDANCY_LOST,
    EVENT_POWER_REDUNDANCY_RESTORED,
    EVENT_POWER_SUPPLY_FAILURE,
    EVENT_POWER_SUPPLY_RESTORED,
    EVENT_STACK_MASTER_CHANGE,
    EVENT_STACK_MEMBER_ADDED,
    EVENT_STACK_MEMBER_LOST,
    ParsedSyslog,
)

_CISCO_INTERFACE = re.compile(r"(?:Interface|interface)\s+(\S+?),")
_ROUTEROS_INTERFACE = re.compile(r"^(\S+)\s+link\s+(?:up|down)\b", re.IGNORECASE)


@dataclass(frozen=True)
class _AlertSpec:
    name: str
    severity: str
    summary: str
    resolved: bool = False
    active_for: timedelta | None = None


_SPECS = {
    EVENT_LINK_DOWN: _AlertSpec(
        "SyslogLinkDown", "warning", "{device} {interface} link down"
    ),
    EVENT_LINK_UP: _AlertSpec(
        "SyslogLinkDown", "warning", "{device} {interface} link up", resolved=True
    ),
    EVENT_STACK_MEMBER_LOST: _AlertSpec(
        "SyslogStackMemberLoss", "critical", "{device} lost a stack member"
    ),
    EVENT_STACK_MEMBER_ADDED: _AlertSpec(
        "SyslogStackMemberLoss",
        "critical",
        "{device} stack member added",
        resolved=True,
    ),
    EVENT_STACK_MASTER_CHANGE: _AlertSpec(
        "SyslogStackMasterChange",
        "critical",
        "{device} stack master changed",
        active_for=timedelta(minutes=5),
    ),
    EVENT_FAN_FAILURE: _AlertSpec(
        "SyslogFanFailure", "critical", "{device} fan failure"
    ),
    EVENT_FAN_RESTORED: _AlertSpec(
        "SyslogFanFailure", "critical", "{device} fan restored", resolved=True
    ),
    EVENT_POWER_SUPPLY_FAILURE: _AlertSpec(
        "SyslogPowerSupplyFailure", "critical", "{device} power supply failure"
    ),
    EVENT_POWER_SUPPLY_RESTORED: _AlertSpec(
        "SyslogPowerSupplyFailure",
        "critical",
        "{device} power supply restored",
        resolved=True,
    ),
    EVENT_POWER_REDUNDANCY_LOST: _AlertSpec(
        "SyslogPowerRedundancyLost", "warning", "{device} lost power redundancy"
    ),
    EVENT_POWER_REDUNDANCY_RESTORED: _AlertSpec(
        "SyslogPowerRedundancyLost",
        "warning",
        "{device} power redundancy restored",
        resolved=True,
    ),
}


def _stamp(value: datetime) -> str:
    current = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return current.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _interface(message: str) -> str | None:
    match = _CISCO_INTERFACE.search(message) or _ROUTEROS_INTERFACE.search(message)
    return match.group(1) if match is not None else None


def build_alert(
    parsed: ParsedSyslog, device: Device | None, source_ip: str
) -> dict[str, Any] | None:
    spec = _SPECS.get(parsed.event_type)
    if spec is None:
        return None
    interface = _interface(parsed.message)
    name = device.name if device is not None else parsed.hostname or source_ip
    labels = {
        "alertname": spec.name,
        "severity": spec.severity,
        "device": name,
        "source": "syslog",
    }
    if interface is not None:
        labels["interface"] = interface
    if device is not None:
        labels["device_id"] = str(device.public_id)
        if device.site is not None:
            labels["site"] = device.site.code
        if device.parent is not None:
            labels["parent_device_id"] = str(device.parent.public_id)

    starts_at = parsed.occurred_at
    alert: dict[str, Any] = {
        "labels": labels,
        "annotations": {
            "summary": spec.summary.format(
                device=name, interface=interface or "interface"
            ),
            "description": parsed.message[:1000],
        },
        "startsAt": _stamp(starts_at),
    }
    if spec.resolved:
        alert["endsAt"] = _stamp(starts_at)
    elif spec.active_for is not None:
        alert["endsAt"] = _stamp(starts_at + spec.active_for)
    return alert
