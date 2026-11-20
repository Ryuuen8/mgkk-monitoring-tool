"""Optional, read-only SSH collection for data SNMP cannot provide.

Profiles opt in with ``ssh.enabled`` (off by default) and may only list
``show``/``display`` commands.  Sessions are capped per device and globally,
and the blocking Netmiko driver runs in a worker thread.
"""

import asyncio
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from netmiko import ConnectHandler

from app.collectors.base import NeighborData
from app.models import CollectorType, CredentialType, Device, OsFamily
from app.profiles import ProfileSSH
from app.services.credentials import decrypt_secret

logger = logging.getLogger(__name__)

MAX_GLOBAL_SESSIONS = 4
MAX_OUTPUT_CHARS = 20_000
CONNECT_TIMEOUT_SECONDS = 10
COMMAND_TIMEOUT_SECONDS = 30

_READ_ONLY = re.compile(r"^(show|display)\s+\S", re.IGNORECASE)
_UNSAFE = re.compile(r"[|;&`$<>\\\r\n]")

_DRIVERS = {
    OsFamily.IOS: "cisco_ios",
    OsFamily.IOSXE: "cisco_xe",
    OsFamily.NXOS: "cisco_nxos",
    OsFamily.ROUTEROS: "mikrotik_routeros",
    OsFamily.LINUX: "linux",
}

_VERSION_PATTERNS = (
    re.compile(r"Cisco IOS XE Software, Version\s+(\S+)"),
    re.compile(r"Cisco IOS Software.*?Version\s+(\S+?),"),
    re.compile(r"(?im)^NXOS:\s+version\s+(\S+)"),
    re.compile(r"(?im)^\s*version:\s*(\S+)"),
)
_MODEL_PATTERNS = (
    re.compile(r"(?im)^[Mm]odel [Nn]umber\s*:\s*(\S+)"),
    re.compile(r"(?im)^[Cc]isco\s+(\S+)\s+\([^)]*\)\s+processor"),
    re.compile(r"(?im)^[Cc]isco\s+(\S+)\s+chassis"),
    re.compile(r"(?im)^PID:\s*([^,\s]+)"),
)
_SERIAL_PATTERNS = (
    re.compile(r"(?im)^[Pp]rocessor [Bb]oard ID\s+(\S+)"),
    re.compile(r"(?im)^[Ss]ystem [Ss]erial [Nn]umber\s*:\s*(\S+)"),
    re.compile(r"(?im)^[Ss]erial [Nn]umber\s*:\s*(\S+)"),
    re.compile(r"(?im)^SN:\s*([^,\s]+)"),
)
_HOSTNAME_PATTERN = re.compile(r"(?m)^([\w.-]+)\s+uptime is\b")

_BLOCK_SEPARATOR = re.compile(r"(?m)^\s*-{3,}\s*$")
_CDP_DEVICE = re.compile(r"(?m)^\s*Device ID:\s*(.+?)\s*$")
_CDP_INTERFACE = re.compile(
    r"(?m)^\s*Interface:\s*([^,]+?)\s*,\s*"
    r"Port ID \(outgoing port\):\s*(.+?)\s*$"
)
_CDP_PLATFORM = re.compile(
    r"(?m)^\s*Platform:\s*(.+?)\s*,\s*Capabilities:\s*(.*?)\s*$"
)
_CDP_ADDRESS = re.compile(r"(?m)^\s*IP(?:v4)? address:\s*(\S+)\s*$")
_LLDP_LOCAL = re.compile(
    r"(?m)^\s*Local (?:Intf|Port id):\s*(\S+)\s*$", re.IGNORECASE
)
_LLDP_CHASSIS = re.compile(r"(?m)^\s*Chassis id:\s*(\S+)\s*$", re.IGNORECASE)
_LLDP_PORT = re.compile(r"(?m)^\s*Port id:\s*(\S+)\s*$", re.IGNORECASE)
_LLDP_SYSTEM = re.compile(r"(?m)^\s*System Name:\s*(.+?)\s*$", re.IGNORECASE)
_LLDP_DESCRIPTION = re.compile(
    r"(?m)^\s*System Description:\s*(.+?)\s*$", re.IGNORECASE
)
_LLDP_CAPABILITIES = re.compile(
    r"(?m)^\s*System Capabilities:\s*(.+?)\s*$", re.IGNORECASE
)
_LLDP_ADDRESS = re.compile(r"(?m)^\s*IP(?:v4)?:\s*(\S+)\s*$")

_global_sessions = asyncio.Semaphore(MAX_GLOBAL_SESSIONS)
_device_sessions: dict[int, tuple[int, asyncio.Semaphore]] = {}


@dataclass(frozen=True)
class SSHOutput:
    command: str
    output: str


@dataclass(frozen=True)
class SSHInventory:
    hostname: str | None = None
    model: str | None = None
    serial_number: str | None = None
    os_version: str | None = None

    def as_dict(self) -> dict[str, str]:
        values = {
            "hostname": self.hostname,
            "model": self.model,
            "serial_number": self.serial_number,
            "os_version": self.os_version,
        }
        return {key: value for key, value in values.items() if value is not None}


def read_only_commands(commands: Sequence[str]) -> list[str]:
    """Drop anything that is not a plain, read-only show/display command."""
    allowed: list[str] = []
    for command in commands:
        text = command.strip()
        if not _READ_ONLY.match(text) or _UNSAFE.search(text):
            logger.warning("SSH command rejected (not read-only): %r", command)
            continue
        allowed.append(text)
    return allowed


def driver_for(device: Device) -> str | None:
    if device.os_family in _DRIVERS:
        return _DRIVERS[device.os_family]
    if device.collector is CollectorType.CISCO:
        return "cisco_ios"
    return None


def _semaphore_for(device_id: int, limit: int) -> asyncio.Semaphore:
    current = _device_sessions.get(device_id)
    if current is None or current[0] != limit:
        current = (limit, asyncio.Semaphore(limit))
        _device_sessions[device_id] = current
    return current[1]


def _connection_parameters(device: Device) -> dict[str, Any] | None:
    profile = device.ssh_credential_profile
    if (
        profile is None
        or profile.credential_type not in {CredentialType.SSH, CredentialType.CISCO_SSH}
        or not profile.username
    ):
        return None
    driver = driver_for(device)
    if driver is None:
        return None
    return {
        "device_type": driver,
        "host": str(device.mgmt_ip),
        "port": profile.port or 22,
        "username": profile.username,
        "password": decrypt_secret(profile.secret_ciphertext),
        "conn_timeout": CONNECT_TIMEOUT_SECONDS,
        "auth_timeout": CONNECT_TIMEOUT_SECONDS,
        "banner_timeout": CONNECT_TIMEOUT_SECONDS,
        "timeout": COMMAND_TIMEOUT_SECONDS,
        "fast_cli": False,
    }


def _run_session(
    parameters: Mapping[str, Any], commands: Sequence[str]
) -> list[SSHOutput]:
    outputs: list[SSHOutput] = []
    with ConnectHandler(**parameters) as connection:
        for command in commands:
            output = connection.send_command(
                command, read_timeout=COMMAND_TIMEOUT_SECONDS
            )
            outputs.append(SSHOutput(command=command, output=str(output)))
    return outputs


async def run_commands(
    device: Device,
    profile: ProfileSSH,
    *,
    runner: Any | None = None,
) -> list[SSHOutput]:
    """Collect the profile's read-only commands, or nothing when disabled."""
    if not profile.enabled:
        return []
    commands = read_only_commands(profile.commands)
    if not commands:
        return []
    parameters = _connection_parameters(device)
    if parameters is None:
        logger.info("SSH collection skipped for %s: no usable SSH profile", device.name)
        return []
    execute = runner or _run_session
    async with _global_sessions, _semaphore_for(device.id, profile.max_sessions):
        return await asyncio.to_thread(execute, parameters, commands)


def _first_match(patterns: Sequence[re.Pattern[str]], text: str) -> str | None:
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def parse_inventory(outputs: Sequence[SSHOutput]) -> SSHInventory:
    text = "\n".join(output.output for output in outputs)
    hostname = _first_match((_HOSTNAME_PATTERN,), text)
    return SSHInventory(
        hostname=hostname,
        model=_first_match(_MODEL_PATTERNS, text),
        serial_number=_first_match(_SERIAL_PATTERNS, text),
        os_version=_first_match(_VERSION_PATTERNS, text),
    )


def snapshots(
    outputs: Sequence[SSHOutput],
) -> dict[str, list[dict[str, Any]]]:
    if not outputs:
        return {}
    result: dict[str, list[dict[str, Any]]] = {
        "ssh": [
            {"command": item.command, "output": item.output[:MAX_OUTPUT_CHARS]}
            for item in outputs
        ]
    }
    inventory = parse_inventory(outputs).as_dict()
    if inventory:
        result["ssh_inventory"] = [inventory]
    return result


def _mac_address(value: str) -> str | None:
    digits = re.sub(r"[.:-]", "", value.strip()).lower()
    if re.fullmatch(r"[0-9a-f]{12}", digits):
        return ":".join(digits[index : index + 2] for index in range(0, 12, 2))
    return None


def parse_cdp_neighbors(text: str) -> list[NeighborData]:
    """Extract adjacencies from ``show cdp neighbors detail`` output."""
    neighbors: list[NeighborData] = []
    for block in _BLOCK_SEPARATOR.split(text):
        device = _CDP_DEVICE.search(block)
        interface = _CDP_INTERFACE.search(block)
        if device is None or interface is None:
            continue
        platform = _CDP_PLATFORM.search(block)
        address = _CDP_ADDRESS.search(block)
        neighbors.append(
            NeighborData(
                protocol="cdp",
                local_interface=interface.group(1).strip(),
                remote_device=device.group(1).strip(),
                remote_interface=interface.group(2).strip(),
                remote_platform=platform.group(1).strip() if platform else None,
                remote_address=address.group(1) if address else None,
                capabilities=(
                    platform.group(2).strip() or None if platform else None
                ),
            )
        )
    return neighbors


def parse_lldp_neighbors(text: str) -> list[NeighborData]:
    """Extract adjacencies from ``show lldp neighbors detail`` output."""
    neighbors: list[NeighborData] = []
    for block in _BLOCK_SEPARATOR.split(text):
        local = _LLDP_LOCAL.search(block)
        if local is None:
            continue
        chassis = _LLDP_CHASSIS.search(block)
        port = _LLDP_PORT.search(block)
        system = _LLDP_SYSTEM.search(block)
        description = _LLDP_DESCRIPTION.search(block)
        capabilities = _LLDP_CAPABILITIES.search(block)
        address = _LLDP_ADDRESS.search(block)
        chassis_id = chassis.group(1) if chassis else None
        neighbors.append(
            NeighborData(
                protocol="lldp",
                local_interface=local.group(1).strip(),
                remote_device=(
                    system.group(1).strip() if system else chassis_id
                ),
                remote_interface=port.group(1).strip() if port else None,
                remote_platform=(
                    description.group(1).strip() if description else None
                ),
                remote_address=address.group(1) if address else None,
                remote_mac=(
                    _mac_address(chassis_id) if chassis_id else None
                ),
                capabilities=(
                    capabilities.group(1).strip() if capabilities else None
                ),
            )
        )
    return neighbors


def neighbors_from_outputs(
    outputs: Sequence[SSHOutput],
) -> list[NeighborData]:
    neighbors: list[NeighborData] = []
    for item in outputs:
        command = item.command.strip().lower()
        if command.startswith("show cdp neighbors"):
            neighbors.extend(parse_cdp_neighbors(item.output))
        elif command.startswith("show lldp neighbors"):
            neighbors.extend(parse_lldp_neighbors(item.output))
    return neighbors


def missing_interface_neighbors(
    existing: Sequence[NeighborData], parsed: Sequence[NeighborData]
) -> list[NeighborData]:
    """SSH adjacencies only fill interfaces that SNMP reported nothing for."""
    covered = {item.local_interface.strip().lower() for item in existing}
    seen: set[tuple[str, str, str]] = set()
    missing: list[NeighborData] = []
    for item in parsed:
        local = item.local_interface.strip().lower()
        key = (local, item.remote_device or "", item.remote_interface or "")
        if local in covered or key in seen:
            continue
        seen.add(key)
        missing.append(item)
    return missing
