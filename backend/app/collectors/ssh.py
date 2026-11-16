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
