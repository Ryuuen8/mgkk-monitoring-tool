"""Profile-driven SNMP polling: metrics, labels, units and replay."""

import asyncio
from typing import Any

import pytest
from app.collectors.base import HealthData
from app.collectors.generic_snmp import collector as generic
from app.collectors.profile_engine import poll_profile
from app.profiles import get_registry
from pysnmp.hlapi.v3arch import asyncio as hlapi


class FakeEngine:
    def close_dispatcher(self) -> None:
        return None


def _fake_engine() -> FakeEngine:
    return FakeEngine()


def _profile(name: str):
    registry = get_registry()
    profile = registry.get(name)
    assert profile is not None
    return profile


def _walk_tables() -> dict[str, dict[int, Any]]:
    return {
        "1.3.6.1.2.1.31.1.1.1.1": {1: "eth0", 2: "eth1"},
        "1.3.6.1.2.1.2.2.1.2": {1: "Ethernet 0", 2: "Ethernet 1"},
        "1.3.6.1.2.1.2.2.1.7": {1: 1, 2: 2},
        "1.3.6.1.2.1.2.2.1.8": {1: 1, 2: 2},
        "1.3.6.1.2.1.31.1.1.1.15": {1: 1000, 2: 0},
        "1.3.6.1.2.1.31.1.1.1.6": {1: 123_456_789, 2: 0},
        "1.3.6.1.2.1.31.1.1.1.10": {1: 987_654_321, 2: 0},
        "1.3.6.1.2.1.2.2.1.14": {1: 3, 2: 0},
        "1.3.6.1.2.1.2.2.1.20": {1: 4, 2: 0},
        "1.3.6.1.2.1.2.2.1.13": {1: 5, 2: 0},
        "1.3.6.1.2.1.2.2.1.19": {1: 6, 2: 0},
        "1.3.6.1.2.1.10.7.2.1.3": {1: 7, 2: 0},
        "1.3.6.1.2.1.25.3.3.1.2": {1: 20, 2: 80},
        "1.3.6.1.2.1.25.2.3.1.2": {
            1: "1.3.6.1.2.1.25.2.1.2",
            2: "1.3.6.1.2.1.25.2.1.4",
        },
        "1.3.6.1.2.1.25.2.3.1.4": {1: 1024, 2: 1024},
        "1.3.6.1.2.1.25.2.3.1.5": {1: 1000, 2: 2048},
        "1.3.6.1.2.1.25.2.3.1.6": {1: 400, 2: 1900},
    }


def _scalars() -> dict[str, Any]:
    return {
        "1.3.6.1.2.1.1.1.0": "MGKK lab generic Linux host",
        "1.3.6.1.2.1.1.2.0": "1.3.6.1.4.1.8072.3.2.10",
        "1.3.6.1.2.1.1.3.0": 123_456,
        "1.3.6.1.2.1.1.5.0": "lab-linux",
    }


def _patch_generic(monkeypatch):
    tables = _walk_tables()
    scalars = _scalars()

    async def fake_walk(_engine, _auth, _target, oid):
        return tables.get(oid, {})

    async def fake_get(_engine, _auth, _target, oids):
        return {oid: scalars[oid] for oid in oids if oid in scalars}

    async def fake_standard_health(*_args, **_kwargs):
        return HealthData()

    async def fake_lldp(*_args, **_kwargs):
        return []

    monkeypatch.setattr(generic, "snmp_walk", fake_walk)
    monkeypatch.setattr(generic, "snmp_get", fake_get)
    monkeypatch.setattr(generic, "poll_standard_health", fake_standard_health)
    monkeypatch.setattr(generic, "poll_lldp_neighbors", fake_lldp)
    return tables


async def test_generic_profile_drives_system_interface_and_health(monkeypatch):
    _patch_generic(monkeypatch)

    result = await poll_profile(
        _fake_engine(), object(), object(), _profile("generic-snmp"),
        device_name="lab-linux",
    )

    assert result.system.name == "lab-linux"
    assert result.system.description == "MGKK lab generic Linux host"
    assert result.system.uptime_seconds == 1234
    first = result.interfaces[1]
    assert first["name"] == "eth0"
    assert first["description"] == "Ethernet 0"
    assert first["admin"] == 1
    assert first["oper"] == 1
    assert first["speed_bps"] == 1_000_000_000
    assert first["in_octets"] == 123_456_789
    assert result.interfaces[2]["speed_bps"] is None
    values = result.interface_series[1]
    assert values["interface_in_octets_total"] == 123_456_789
    assert values["interface_out_octets_total"] == 987_654_321
    assert values["interface_in_crc_errors_total"] == 7
    assert result.interface_kinds["interface_in_octets_total"] == "counter"
    assert result.health.cpu_usage_percent == pytest.approx(50)
    assert 0 <= result.health.cpu_usage_percent <= 100
    assert result.health.memory_total_bytes == 1_024_000
    assert result.health.memory_used_bytes == 409_600
    assert result.device_series["device_cpu_usage_percent"] == pytest.approx(50)
    assert result.device_kinds["device_cpu_usage_percent"] == "gauge"
    assert result.per_vlan_walk is False


async def test_cisco_profile_reports_hardware_health(monkeypatch):
    tables = _walk_tables()
    tables.update(
        {
            "1.3.6.1.4.1.9.9.109.1.1.1.1.8": {1: 37},
            "1.3.6.1.4.1.9.9.48.1.1.1.5": {1: 300_000_000},
            "1.3.6.1.4.1.9.9.48.1.1.1.6": {1: 700_000_000},
            "1.3.6.1.4.1.9.9.13.1.3.1.7": {1: 41},
            "1.3.6.1.4.1.9.9.13.1.4.1.3": {1: 1, 2: 5},
            "1.3.6.1.4.1.9.9.13.1.5.1.3": {1: 1, 2: 1},
            "1.3.6.1.4.1.9.9.117.1.1.2.1.2": {1: 2, 2: 2},
            "1.3.6.1.4.1.9.9.500.1.2.1.1.3": {1: 1, 2: 2},
            "1.3.6.1.4.1.9.9.500.1.2.1.1.6": {1: 4, 2: 4},
            "1.3.6.1.4.1.9.9.305.1.1.1": {},
        }
    )
    scalars = {
        "1.3.6.1.2.1.1.1.0": "Cisco IOS XE Software, Version 17.03.04",
        "1.3.6.1.2.1.1.2.0": "1.3.6.1.4.1.9.1.2494",
        "1.3.6.1.2.1.1.3.0": 987_654,
        "1.3.6.1.2.1.1.5.0": "lab-c9300",
    }

    async def fake_walk(_engine, _auth, _target, oid):
        return tables.get(oid, {})

    async def fake_get(_engine, _auth, _target, oids):
        return {oid: scalars[oid] for oid in oids if oid in scalars}

    async def fake_standard_health(*_args, **_kwargs):
        return HealthData()

    async def fake_lldp(*_args, **_kwargs):
        return []

    monkeypatch.setattr(generic, "snmp_walk", fake_walk)
    monkeypatch.setattr(generic, "snmp_get", fake_get)
    monkeypatch.setattr(generic, "poll_standard_health", fake_standard_health)
    monkeypatch.setattr(generic, "poll_lldp_neighbors", fake_lldp)

    result = await poll_profile(
        _fake_engine(), object(), object(), _profile("cisco-iosxe"),
        device_name="lab-c9300",
    )

    health = result.health
    assert health.cpu_usage_percent == pytest.approx(37)
    assert health.memory_used_bytes == 300_000_000
    assert health.memory_total_bytes == 1_000_000_000
    assert health.temperature_celsius == pytest.approx(41)
    assert health.fans_ok is True
    assert health.power_supplies_ok is True
    assert health.power_supplies_total == 2
    assert health.power_supplies_failed == 0
    assert 0 <= health.cpu_usage_percent <= 100
    assert result.device_series["device_fan_status"] == 1
    assert result.device_series["device_power_supply_status"] == 1
    assert result.device_series["device_power_redundancy_status"] == 1
    assert result.device_series["device_stack_members_total"] == 2
    assert result.device_series["device_stack_ready"] == 1
    assert result.device_series["device_stack_roles_ok"] == 1
    assert result.per_vlan_walk is True


async def test_counters_are_exported_as_absolute_values_after_a_reset(monkeypatch):
    tables = _patch_generic(monkeypatch)

    first = await poll_profile(
        _fake_engine(), object(), object(), _profile("generic-snmp"),
        device_name="lab-linux",
    )
    tables["1.3.6.1.2.1.31.1.1.1.6"] = {1: 20, 2: 0}
    second = await poll_profile(
        _fake_engine(), object(), object(), _profile("generic-snmp"),
        device_name="lab-linux",
    )

    assert first.interface_series[1]["interface_in_octets_total"] == 123_456_789
    assert second.interface_series[1]["interface_in_octets_total"] == 20


async def _open_agent(agent: Any):
    engine = hlapi.SnmpEngine()
    target = await hlapi.UdpTransportTarget.create(
        (agent.host, agent.port), timeout=1.0, retries=0
    )
    return engine, hlapi.CommunityData(agent.community, mpModel=1), target


async def _poll_until_ready(agent: Any, profile_name: str):
    last_error: Exception | None = None
    for _ in range(20):
        engine, auth, target = await _open_agent(agent)
        try:
            result = await poll_profile(
                engine, auth, target, _profile(profile_name),
                device_name="replay",
            )
        except OSError as exc:
            last_error = exc
        else:
            if result.system.name:
                return result
        finally:
            engine.close_dispatcher()
        await asyncio.sleep(0.25)
    raise AssertionError(f"snmpsim did not answer: {last_error}")


async def test_generic_walk_replays_through_snmpsim(snmpsim_agent):
    agent = snmpsim_agent("generic-snmp.snmprec")
    result = await _poll_until_ready(agent, "generic-snmp")

    assert result.system.name == "lab-linux"
    assert result.system.uptime_seconds == 1234
    assert result.interfaces[1]["name"] == "eth0"
    assert result.interfaces[1]["speed_bps"] == 1_000_000_000
    assert result.interface_series[1]["interface_in_octets_total"] == 123_456_789
    assert result.health.cpu_usage_percent == pytest.approx(50)
    assert result.health.memory_total_bytes == 1_024_000


async def test_cisco_walk_replays_through_snmpsim(snmpsim_agent):
    agent = snmpsim_agent("cisco-iosxe.snmprec")
    result = await _poll_until_ready(agent, "cisco-iosxe")

    assert result.system.name == "lab-c9300"
    assert result.interfaces[1]["name"] == "GigabitEthernet1/0/1"
    assert result.interface_series[1]["interface_in_octets_total"] == 5_000_000_000
    assert result.health.cpu_usage_percent == pytest.approx(37)
    assert result.health.memory_total_bytes == 1_000_000_000
    assert result.health.fans_ok is True
    assert result.health.power_supplies_ok is True
    assert result.device_series["device_stack_members_total"] == 2
    assert result.device_series["device_stack_ready"] == 1
