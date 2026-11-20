"""Optional SSH plugin: allowlist, session limits and output parsing."""

import asyncio
import time
from types import SimpleNamespace

from app.collectors import ssh
from app.collectors.base import NeighborData
from app.models import CollectorType, CredentialType, OsFamily
from app.profiles import ProfileSSH
from app.services.credentials import encrypt_secret
from cryptography.fernet import Fernet

SHOW_VERSION = """\
lab-c9300 uptime is 1 day, 2 hours, 3 minutes
Cisco IOS XE Software, Version 17.03.04
cisco C9300-48P (X86) processor with 8388608K bytes of memory.
Processor Board ID FCW2140L0AB
Model Number                       : C9300-48P
"""

SHOW_INVENTORY = """\
NAME: "Chassis", DESCR: "Cisco Catalyst 9300 48-port"
PID: C9300-48P         , VID: V02  , SN: FCW2140L0AB
"""


SHOW_CDP = """\
-------------------------
Device ID: SW2.lab.local
Entry address(es):
  IP address: 192.0.2.2
Platform: cisco C9300-48P,  Capabilities: Switch IGMP
Interface: GigabitEthernet1/0/24,  Port ID (outgoing port): GigabitEthernet1/0/1
Holdtime : 155 sec

-------------------------
Device ID: R1.lab.local
Entry address(es):
  IP address: 192.0.2.3
Platform: cisco ISR4331/K9,  Capabilities: Router
Interface: GigabitEthernet1/0/1,  Port ID (outgoing port): GigabitEthernet0/0/1
Holdtime : 132 sec
"""

SHOW_LLDP = """\
------------------------------------------------
Local Intf: GigabitEthernet1/0/2
Chassis id: 0011.2233.4455
Port id: GigabitEthernet1/0/9
Port Description: uplink
System Name: sw3.lab.local
System Description: Cisco IOS Software
Time remaining: 96 seconds
System Capabilities: B,R
Enabled Capabilities: B
Management Addresses:
    IP: 192.0.2.4
"""


def _device(key: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=100,
        name="lab-c9300",
        mgmt_ip="192.0.2.20",
        os_family=OsFamily.IOSXE,
        collector=CollectorType.CISCO,
        ssh_credential_profile=SimpleNamespace(
            credential_type=CredentialType.CISCO_SSH,
            username="monitor",
            secret_ciphertext=key,
            port=22,
        ),
    )


def test_only_read_only_show_commands_are_allowed() -> None:
    commands = ssh.read_only_commands(
        [
            "show version",
            "display version",
            "configure terminal",
            "show running-config",
            "show version | redirect flash:copy.txt",
            "show version; reload",
            "show version\nreload",
        ]
    )

    assert commands == ["show version", "display version", "show running-config"]


async def test_disabled_profiles_do_not_open_a_session() -> None:
    calls: list[object] = []

    def runner(parameters, commands):
        calls.append((parameters, commands))
        return []

    outputs = await ssh.run_commands(
        _device("unused"),
        ProfileSSH(enabled=False, commands=["show version"]),
        runner=runner,
    )

    assert outputs == []
    assert calls == []


async def test_run_commands_uses_the_ssh_profile_and_read_only_list(
    monkeypatch,
) -> None:
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    device = _device(encrypt_secret("monitor-password"))
    seen: dict[str, object] = {}

    def runner(parameters, commands):
        seen["parameters"] = parameters
        seen["commands"] = commands
        return [ssh.SSHOutput(command=commands[0], output=SHOW_VERSION)]

    outputs = await ssh.run_commands(
        device,
        ProfileSSH(
            enabled=True,
            commands=["show version", "reload"],
            max_sessions=1,
        ),
        runner=runner,
    )

    assert seen["commands"] == ["show version"]
    parameters = seen["parameters"]
    assert parameters["device_type"] == "cisco_xe"  # type: ignore[index]
    assert parameters["username"] == "monitor"  # type: ignore[index]
    assert parameters["password"] == "monitor-password"  # type: ignore[index]
    assert outputs[0].command == "show version"


async def test_per_device_session_limit_is_strict(monkeypatch) -> None:
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    device = _device(encrypt_secret("monitor-password"))
    device.id = 101
    active = 0
    peak = 0

    def runner(parameters, commands):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        time.sleep(0.05)
        active -= 1
        return []

    profile = ProfileSSH(enabled=True, commands=["show version"], max_sessions=1)
    await asyncio.gather(
        *(ssh.run_commands(device, profile, runner=runner) for _ in range(3))
    )

    assert peak == 1


def test_parses_inventory_from_show_output() -> None:
    inventory = ssh.parse_inventory(
        [
            ssh.SSHOutput(command="show version", output=SHOW_VERSION),
            ssh.SSHOutput(command="show inventory", output=SHOW_INVENTORY),
        ]
    )

    assert inventory.hostname == "lab-c9300"
    assert inventory.os_version == "17.03.04"
    assert inventory.model == "C9300-48P"
    assert inventory.serial_number == "FCW2140L0AB"
    assert ssh.snapshots(
        [ssh.SSHOutput(command="show version", output=SHOW_VERSION)]
    )["ssh_inventory"] == [inventory.as_dict()]


def test_parses_cdp_neighbors_from_show_output() -> None:
    neighbors = ssh.parse_cdp_neighbors(SHOW_CDP)

    assert [item.local_interface for item in neighbors] == [
        "GigabitEthernet1/0/24",
        "GigabitEthernet1/0/1",
    ]
    first = neighbors[0]
    assert first.protocol == "cdp"
    assert first.remote_device == "SW2.lab.local"
    assert first.remote_interface == "GigabitEthernet1/0/1"
    assert first.remote_platform == "cisco C9300-48P"
    assert first.remote_address == "192.0.2.2"
    assert first.capabilities == "Switch IGMP"


def test_parses_lldp_neighbors_from_show_output() -> None:
    neighbors = ssh.parse_lldp_neighbors(SHOW_LLDP)

    assert len(neighbors) == 1
    item = neighbors[0]
    assert item.protocol == "lldp"
    assert item.local_interface == "GigabitEthernet1/0/2"
    assert item.remote_device == "sw3.lab.local"
    assert item.remote_interface == "GigabitEthernet1/0/9"
    assert item.remote_mac == "00:11:22:33:44:55"
    assert item.remote_address == "192.0.2.4"
    assert item.capabilities == "B,R"


def test_ssh_neighbors_only_fill_interfaces_snmp_missed() -> None:
    outputs = [
        ssh.SSHOutput(command="show cdp neighbors detail", output=SHOW_CDP),
        ssh.SSHOutput(command="show lldp neighbors detail", output=SHOW_LLDP),
    ]
    parsed = ssh.neighbors_from_outputs(outputs)
    assert len(parsed) == 3

    existing = [
        NeighborData(
            protocol="lldp",
            local_interface="gigabitethernet1/0/2",
            remote_device="snmp-seen",
        )
    ]
    missing = ssh.missing_interface_neighbors(existing, parsed)

    assert {item.local_interface for item in missing} == {
        "GigabitEthernet1/0/24",
        "GigabitEthernet1/0/1",
    }
    assert ssh.neighbors_from_outputs(
        [ssh.SSHOutput(command="show version", output=SHOW_VERSION)]
    ) == []
