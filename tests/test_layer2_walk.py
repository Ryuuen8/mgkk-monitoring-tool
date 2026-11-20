"""Layer 2 replay tests: VLANs, membership, MAC table and spanning tree."""

import asyncio
from datetime import UTC, datetime
from typing import Any

from app.collectors.base import (
    BridgeData,
    Layer2Result,
    MacData,
    PortVlanData,
    StpPortData,
    VlanData,
)
from app.collectors.generic_snmp.collector import vlan_auth
from app.collectors.layer2 import decode_port_bitmap, poll_layer2, poll_vlan_bridge
from app.models import (
    AlertEvent,
    CredentialProfile,
    CredentialType,
    Device,
    MacEntry,
    Site,
    SnmpAuthProtocol,
    SnmpPrivacyProtocol,
    StpBridge,
    StpPort,
    Vlan,
)
from app.services.credentials import encrypt_secret
from app.worker import save_layer2, telemetry
from pysnmp.hlapi.v3arch import asyncio as hlapi
from sqlalchemy import select

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


async def _replay(agent: Any) -> Layer2Result:
    engine = hlapi.SnmpEngine()
    try:
        target = await hlapi.UdpTransportTarget.create(
            (agent.host, agent.port), timeout=0.5, retries=0
        )
        auth = hlapi.CommunityData(agent.community, mpModel=1)
        for _ in range(20):
            try:
                result = await poll_layer2(engine, auth, target)
            except OSError:
                pass
            else:
                if result.vlans and result.ports and result.macs:
                    return result
            await asyncio.sleep(0.25)
        raise AssertionError("snmpsim did not serve the full Layer 2 walk")
    finally:
        engine.close_dispatcher()


def test_decode_port_bitmap() -> None:
    assert decode_port_bitmap(b"\xd0") == {1, 2, 4}
    assert decode_port_bitmap(b"\x00\x80") == {9}
    assert decode_port_bitmap(b"") == set()


async def test_recorded_layer2_walk_reports_vlans_ports_and_stp(
    snmpsim_agent: Any,
) -> None:
    agent = snmpsim_agent("generic-switching.snmprec")
    result = await _replay(agent)

    assert [(vlan.vlan_id, vlan.name) for vlan in result.vlans] == [
        (10, "USERS"),
        (20, "VOICE"),
    ]
    ports = {
        (port.vlan_id, port.interface): port for port in result.ports
    }
    access = ports[(10, "GigabitEthernet1/0/1")]
    assert access.tagged is False
    assert access.pvid is True
    trunk = ports[(10, "GigabitEthernet1/0/2")]
    assert trunk.tagged is True
    assert trunk.pvid is False
    native = ports[(10, "GigabitEthernet1/0/4")]
    assert native.tagged is False
    assert native.pvid is True
    voice = ports[(20, "GigabitEthernet1/0/3")]
    assert voice.tagged is False
    assert voice.pvid is True

    macs = {(mac.vlan_id, mac.mac): mac for mac in result.macs}
    assert macs[(10, "00:11:22:aa:bb:01")].interface == "GigabitEthernet1/0/1"
    assert macs[(10, "00:11:22:aa:bb:02")].interface == "GigabitEthernet1/0/2"
    assert macs[(20, "00:11:22:aa:bb:04")].interface == "GigabitEthernet1/0/3"
    assert all(mac.entry_type == "dynamic" for mac in result.macs)

    bridge = result.bridges[0]
    assert bridge.bridge_address == "00:11:22:33:44:55"
    assert bridge.root_address == "aa:bb:cc:dd:ee:ff"
    assert bridge.root_port == "GigabitEthernet1/0/2"
    assert bridge.is_root is False
    assert bridge.topology_changes == 7

    stp = {port.interface: port for port in result.stp_ports}
    assert stp["GigabitEthernet1/0/2"].role == "root"
    assert stp["GigabitEthernet1/0/1"].state == "forwarding"
    assert stp["GigabitEthernet1/0/3"].state == "blocking"
    assert stp["GigabitEthernet1/0/4"].state == "learning"


async def _poll_vlan(
    agent: Any, vlan_id: int, *, attempts: int = 20
) -> tuple[list[MacData], BridgeData | None, list[StpPortData]]:
    engine = hlapi.SnmpEngine()
    try:
        target = await hlapi.UdpTransportTarget.create(
            (agent.host, agent.port), timeout=0.5, retries=0
        )
        auth = hlapi.CommunityData(f"{agent.community}@{vlan_id}", mpModel=1)
        if_auth = hlapi.CommunityData(agent.community, mpModel=1)
        for _ in range(attempts):
            try:
                macs, bridge, stp_ports = await poll_vlan_bridge(
                    engine, auth, target, vlan_id, if_auth=if_auth
                )
            except OSError:
                pass
            else:
                if macs and bridge is not None and bridge.bridge_address:
                    return macs, bridge, stp_ports
            await asyncio.sleep(0.25)
        raise AssertionError(f"snmpsim did not serve VLAN {vlan_id}")
    finally:
        engine.close_dispatcher()


async def test_cisco_per_vlan_bridge_walks(snmpsim_agent: Any) -> None:
    agent = snmpsim_agent(
        "cisco-vlan-ifname.snmprec",
        extra={
            "public@10": "cisco-vlan10-bridge.snmprec",
            "public@20": "cisco-vlan20-bridge.snmprec",
        },
    )

    macs, bridge, stp_ports = await _poll_vlan(agent, 10)
    assert bridge is not None
    assert (bridge.vlan_id, bridge.is_root) == (10, True)
    assert bridge.topology_changes == 2
    assert bridge.root_address == "00:11:22:33:44:55"
    assert bridge.root_port is None
    assert [(mac.vlan_id, mac.mac, mac.interface) for mac in macs] == [
        (10, "00:11:22:aa:bb:01", "GigabitEthernet1/0/1")
    ]
    assert {port.interface: port.state for port in stp_ports} == {
        "GigabitEthernet1/0/1": "forwarding",
        "GigabitEthernet1/0/2": "forwarding",
    }

    macs, bridge, stp_ports = await _poll_vlan(agent, 20)
    assert bridge is not None
    assert (bridge.vlan_id, bridge.is_root) == (20, False)
    assert bridge.topology_changes == 5
    assert bridge.root_address == "c0:ff:ee:00:00:01"
    assert bridge.root_port == "GigabitEthernet1/0/2"
    assert sorted(mac.mac for mac in macs) == [
        "00:11:22:aa:bb:02",
        "00:11:22:aa:bb:04",
    ]
    states = {port.interface: port.state for port in stp_ports}
    assert states["GigabitEthernet1/0/3"] == "blocking"
    assert {port.role for port in stp_ports if port.role} == {"root"}


def _snmp_device(profile: CredentialProfile) -> Device:
    device = Device(site_id=1, name="cisco-sw", mgmt_ip="192.0.2.10")
    device.credential_profile = profile
    return device


def test_vlan_auth_selects_community_or_context() -> None:
    v2c = CredentialProfile(
        name="v2c",
        credential_type=CredentialType.SNMP_V2C,
        secret_ciphertext=encrypt_secret("readonly"),
        port=161,
    )
    auth, context = vlan_auth(_snmp_device(v2c), 10)
    assert auth.communityName == "readonly@10"
    assert not context.contextName

    v3 = CredentialProfile(
        name="v3",
        credential_type=CredentialType.SNMP_V3,
        username="monitor",
        secret_ciphertext=encrypt_secret("auth-passphrase"),
        privacy_secret_ciphertext=encrypt_secret("priv-passphrase"),
        auth_protocol=SnmpAuthProtocol.SHA,
        privacy_protocol=SnmpPrivacyProtocol.AES128,
        port=161,
    )
    auth, context = vlan_auth(_snmp_device(v3), 20)
    assert auth.userName == "monitor"
    assert context.contextName == "vlan-20"


def _result(*, is_root: bool) -> Layer2Result:
    return Layer2Result(
        vlans=[VlanData(vlan_id=10, name="USERS", source="qbridge")],
        ports=[
            PortVlanData(
                vlan_id=10,
                interface="GigabitEthernet1/0/1",
                tagged=False,
                pvid=True,
            )
        ],
        macs=[
            MacData(
                vlan_id=10,
                mac="00:11:22:aa:bb:01",
                interface="GigabitEthernet1/0/1",
            )
        ],
        bridges=[
            BridgeData(
                vlan_id=10,
                bridge_address="00:11:22:33:44:55",
                root_address=(
                    "00:11:22:33:44:55" if is_root else "aa:bb:cc:dd:ee:ff"
                ),
                root_port=None if is_root else "GigabitEthernet1/0/2",
                is_root=is_root,
                topology_changes=3,
            )
        ],
        stp_ports=[
            StpPortData(
                vlan_id=10,
                interface="GigabitEthernet1/0/1",
                state="forwarding",
                role="designated",
            )
        ],
    )


async def test_save_layer2_tracks_rows_root_changes_and_stale_macs(session) -> None:
    site = Site(code="L2", name="Layer 2")
    session.add(site)
    await session.flush()
    device = Device(
        site_id=site.id, site=site, name="lab-switch", mgmt_ip="192.0.2.10"
    )
    session.add(device)
    await session.flush()

    await save_layer2(session, device, _result(is_root=False), now=NOW)
    await session.commit()

    vlan = await session.scalar(select(Vlan))
    assert vlan is not None
    assert (vlan.vlan_id, vlan.name) == (10, "USERS")
    mac = await session.scalar(select(MacEntry))
    assert mac is not None
    assert mac.interface == "GigabitEthernet1/0/1"
    bridge = await session.scalar(select(StpBridge))
    assert bridge is not None
    assert bridge.is_root is False
    stp = await session.scalar(select(StpPort))
    assert stp is not None
    assert stp.role == "designated"

    await save_layer2(session, device, _result(is_root=True), now=NOW)
    await session.commit()
    alert = await session.scalar(
        select(AlertEvent).where(AlertEvent.alertname == "StpRootBridgeChanged")
    )
    assert alert is not None
    assert alert.status == "firing"
    counters = telemetry.device_counters()
    assert counters["stp_root_changes_total"][("lab-switch", "L2")] == 1.0

    stale = Layer2Result(
        vlans=[VlanData(vlan_id=10, name="USERS", source="qbridge")],
        ports=_result(is_root=True).ports,
        macs=[
            MacData(
                vlan_id=10,
                mac="00:11:22:aa:bb:99",
                interface="GigabitEthernet1/0/2",
            )
        ],
        bridges=_result(is_root=True).bridges,
        stp_ports=_result(is_root=True).stp_ports,
    )
    await save_layer2(session, device, stale, now=NOW)
    await session.commit()
    macs = list(await session.scalars(select(MacEntry)))
    assert [entry.mac for entry in macs] == ["00:11:22:aa:bb:99"]

    empty = Layer2Result()
    await save_layer2(session, device, empty, now=NOW)
    await session.commit()
    assert await session.scalar(select(Vlan)) is not None
    assert await session.scalar(select(MacEntry)) is not None
