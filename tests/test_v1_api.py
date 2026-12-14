import asyncio
import socket
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from app.models import (
    Device,
    DeviceNeighbor,
    MacEntry,
    NetworkInterface,
    TopologyLink,
)
from app.services import prometheus
from cryptography.fernet import Fernet
from httpx import AsyncClient
from pysnmp.hlapi.v3arch import asyncio as hlapi
from sqlalchemy import select


async def create_site(client: AsyncClient) -> dict:
    response = await client.post(
        "/api/v1/sites",
        json={"code": "V1", "name": "Version one site"},
    )
    assert response.status_code == 201
    return response.json()


async def create_device(
    client: AsyncClient, site_id: str, **overrides: object
) -> dict:
    payload: dict[str, object] = {
        "site_id": site_id,
        "name": "v1-router",
        "ip_address": "192.0.2.10",
        "collector": "generic_snmp",
    }
    payload.update(overrides)
    response = await client.post("/api/v1/devices", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def test_v1_site_group_and_device_crud(client: AsyncClient):
    site = await create_site(client)
    group_response = await client.post(
        "/api/v1/groups", json={"name": "Core", "description": "Core devices"}
    )
    assert group_response.status_code == 201
    group_id = group_response.json()["id"]
    assert UUID(site["id"])
    assert UUID(group_id)

    parent = await create_device(
        client,
        site["id"],
        name="parent",
        collector="mikrotik",
        vendor="MikroTik",
    )
    child = await create_device(
        client,
        site["id"],
        name="child",
        parent_device_id=parent["id"],
    )

    assert UUID(parent["id"])
    assert parent["collector"] == "mikrotik"
    assert child["parent_device_id"] == parent["id"]

    listed = await client.get(
        "/api/v1/devices",
        params={"collector": "mikrotik", "site_id": site["id"]},
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == parent["id"]

    updated = await client.patch(
        f"/api/v1/devices/{child['id']}",
        json={"ip_address": "192.0.2.11"},
    )
    assert updated.status_code == 200
    assert updated.json()["id"] == child["id"]
    assert updated.json()["ip_address"] == "192.0.2.11"

    assert (await client.get(f"/api/v1/groups/{group_id}")).status_code == 200
    assert (await client.delete(f"/api/v1/groups/{group_id}")).status_code == 204


async def test_v1_device_inventory_fields_round_trip(client: AsyncClient):
    site = await create_site(client)
    parent = await create_device(client, site["id"], name="core")
    device = await create_device(
        client,
        site["id"],
        name="edge",
        vendor="cisco",
        model="C9300-48P",
        os_family="iosxe",
        os_version="17.09.04a",
        serial_number="FCW1234ABCD",
        profile="cisco-iosxe",
        ping_count=7,
        ping_timeout_seconds=1.5,
        parent_device_id=parent["id"],
    )

    assert device["vendor"] == "cisco"
    assert device["model"] == "C9300-48P"
    assert device["os_family"] == "iosxe"
    assert device["os_version"] == "17.09.04a"
    assert device["serial_number"] == "FCW1234ABCD"
    assert device["profile"] == "cisco-iosxe"
    assert device["profile_pinned"] is True
    assert device["ping_count"] == 7
    assert device["ping_timeout_seconds"] == 1.5
    assert device["parent_device_id"] == parent["id"]
    assert device["parent_name"] == "core"

    fetched = await client.get(f"/api/v1/devices/{device['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["serial_number"] == "FCW1234ABCD"


async def test_v1_device_defaults_for_profile_and_ping(client: AsyncClient):
    site = await create_site(client)
    device = await create_device(client, site["id"])

    assert device["profile"] is None
    assert device["profile_pinned"] is False
    assert device["ping_count"] == 5
    assert device["ping_timeout_seconds"] == 2.0
    assert device["serial_number"] is None


async def test_v1_profile_override_is_pinned_and_can_be_cleared(
    client: AsyncClient,
):
    site = await create_site(client)
    device = await create_device(client, site["id"])

    assigned = await client.patch(
        f"/api/v1/devices/{device['id']}",
        json={"profile": "  cisco-nxos  "},
    )
    assert assigned.status_code == 200
    assert assigned.json()["profile"] == "cisco-nxos"
    assert assigned.json()["profile_pinned"] is True

    cleared = await client.patch(
        f"/api/v1/devices/{device['id']}", json={"profile": "   "}
    )
    assert cleared.status_code == 200
    assert cleared.json()["profile"] is None
    assert cleared.json()["profile_pinned"] is False


async def test_v1_rejects_out_of_range_ping_settings(client: AsyncClient):
    site = await create_site(client)
    for field, value in (
        ("ping_count", 0),
        ("ping_count", 21),
        ("ping_timeout_seconds", 0),
        ("ping_timeout_seconds", 31),
    ):
        response = await client.post(
            "/api/v1/devices",
            json={
                "site_id": site["id"],
                "name": f"bad-{field}-{value}",
                "ip_address": "192.0.2.30",
                field: value,
            },
        )
        assert response.status_code == 422, response.text


async def test_v1_rejects_null_ping_settings(client: AsyncClient):
    site = await create_site(client)
    device = await create_device(
        client, site["id"], ping_count=9, ping_timeout_seconds=1.5
    )

    for field in ("ping_count", "ping_timeout_seconds"):
        response = await client.patch(
            f"/api/v1/devices/{device['id']}", json={field: None}
        )
        assert response.status_code == 422, response.text
        assert "may not be null" in response.json()["detail"]

    fetched = await client.get(f"/api/v1/devices/{device['id']}")
    assert fetched.json()["ping_count"] == 9
    assert fetched.json()["ping_timeout_seconds"] == 1.5


async def test_v1_mac_is_unique_while_ip_remains_mutable(client: AsyncClient):
    site = await create_site(client)
    device = await create_device(
        client,
        site["id"],
        mac_address="AA-BB-CC-DD-EE-FF",
    )

    changed = await client.patch(
        f"/api/v1/devices/{device['id']}",
        json={"ip_address": "192.0.2.20"},
    )
    assert changed.status_code == 200
    assert changed.json()["id"] == device["id"]
    assert changed.json()["ip_address"] == "192.0.2.20"
    assert changed.json()["mac_address"] == "aa:bb:cc:dd:ee:ff"

    duplicate = await client.post(
        "/api/v1/devices",
        json={
            "site_id": site["id"],
            "name": "duplicate-mac",
            "ip_address": "192.0.2.21",
            "mac_address": "aa:bb:cc:dd:ee:ff",
        },
    )
    assert duplicate.status_code == 409


async def test_v1_device_filters_and_pagination(client: AsyncClient):
    site = await create_site(client)
    await create_device(client, site["id"], name="mikrotik", collector="mikrotik")
    await create_device(client, site["id"], name="generic")

    response = await client.get(
        "/api/v1/devices",
        params={"site_id": site["id"], "collector": "generic_snmp", "limit": 1},
    )
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert len(response.json()["items"]) == 1
    assert response.json()["items"][0]["collector"] == "generic_snmp"


async def test_v1_search_matches_management_ip_and_reports_total(
    client: AsyncClient,
):
    site = await create_site(client)
    await create_device(
        client, site["id"], name="edge", ip_address="198.51.100.7"
    )
    await create_device(
        client, site["id"], name="core", ip_address="198.51.100.8"
    )

    by_ip = await client.get("/api/v1/devices", params={"q": "198.51.100.7"})
    assert by_ip.status_code == 200
    assert by_ip.json()["total"] == 1
    assert by_ip.json()["items"][0]["name"] == "edge"

    second_page = await client.get(
        "/api/v1/devices", params={"limit": 1, "offset": 1}
    )
    assert second_page.status_code == 200
    assert second_page.json()["total"] == 2
    assert len(second_page.json()["items"]) == 1


async def test_v1_os_family_roundtrip_and_filters(client: AsyncClient):
    site = await create_site(client)
    cisco = await create_device(
        client,
        site["id"],
        name="edge-cisco",
        collector="cisco",
        vendor="Cisco",
        model="C9300-48P",
        os_family="iosxe",
    )
    await create_device(
        client,
        site["id"],
        name="linux-server",
        os_family="linux",
    )

    assert cisco["os_family"] == "iosxe"
    assert cisco["os_version"] is None

    by_family = await client.get(
        "/api/v1/devices", params={"os_family": "iosxe"}
    )
    assert by_family.status_code == 200
    assert by_family.json()["total"] == 1
    assert by_family.json()["items"][0]["id"] == cisco["id"]

    by_search = await client.get("/api/v1/devices", params={"q": "c9300"})
    assert by_search.status_code == 200
    assert by_search.json()["total"] == 1
    assert by_search.json()["items"][0]["name"] == "edge-cisco"

    updated = await client.patch(
        f"/api/v1/devices/{cisco['id']}",
        json={"os_family": "ios", "os_version": "17.9.4"},
    )
    assert updated.status_code == 200
    assert updated.json()["os_family"] == "ios"
    assert updated.json()["os_version"] == "17.9.4"

    invalid = await client.get(
        "/api/v1/devices", params={"os_family": "windows"}
    )
    assert invalid.status_code == 422


async def test_v1_site_and_group_search_filters(client: AsyncClient):
    await client.post(
        "/api/v1/sites", json={"code": "ALPHA", "name": "Alpha site"}
    )
    await client.post(
        "/api/v1/sites", json={"code": "BETA", "name": "Beta site"}
    )
    sites = await client.get("/api/v1/sites", params={"q": "alpha"})
    assert sites.status_code == 200
    assert sites.json()["total"] == 1
    assert sites.json()["items"][0]["code"] == "ALPHA"

    await client.post("/api/v1/groups", json={"name": "Core"})
    await client.post("/api/v1/groups", json={"name": "Edge"})
    groups = await client.get("/api/v1/groups", params={"q": "edg"})
    assert groups.status_code == 200
    assert groups.json()["total"] == 1
    assert groups.json()["items"][0]["name"] == "Edge"


async def test_v1_device_status_reads_prometheus_vector(
    client: AsyncClient, monkeypatch
):
    site = await create_site(client)
    device = await create_device(client, site["id"], name="status-device")
    seen: list[str] = []

    async def fake_query(expression: str) -> list[dict]:
        seen.append(expression)
        value = (
            "1"
            if "device_up" in expression
            else "12.5"
            if "latency" in expression
            else "5"
        )
        return [
            {"metric": {"device_id": device["id"]}, "value": [1000, value]}
        ]

    monkeypatch.setattr("app.api.routes.v1.prometheus.query", fake_query)
    response = await client.get(f"/api/v1/devices/{device['id']}/status")

    assert response.status_code == 200
    body = response.json()
    assert body["device_id"] == device["id"]
    assert body["up"] is True
    assert body["latency_ms"] == pytest.approx(12.5)
    assert body["packet_loss_percent"] == pytest.approx(5)
    assert len(seen) == 3


async def test_v1_device_status_uses_last_seen_without_prometheus(
    client: AsyncClient, session, monkeypatch
):
    site = await create_site(client)
    online = await create_device(
        client,
        site["id"],
        name="standalone-online",
        ip_address="192.0.2.11",
        check_type="ping_only",
    )
    stale = await create_device(
        client,
        site["id"],
        name="standalone-stale",
        ip_address="192.0.2.12",
        check_type="ping_only",
    )
    online_device = await session.scalar(
        select(Device).where(Device.public_id == UUID(online["id"]))
    )
    stale_device = await session.scalar(
        select(Device).where(Device.public_id == UUID(stale["id"]))
    )
    assert online_device is not None
    assert stale_device is not None
    online_device.last_seen_at = datetime.now(UTC) - timedelta(seconds=10)
    stale_device.last_seen_at = datetime.now(UTC) - timedelta(minutes=10)
    await session.commit()
    monkeypatch.setattr(prometheus, "metrics_unavailable", lambda: True)

    response = await client.get("/api/v1/devices/status")
    assert response.status_code == 200
    statuses = {item["device_id"]: item for item in response.json()}
    assert statuses[online["id"]]["up"] is True
    assert statuses[online["id"]]["latency_ms"] is None
    assert statuses[stale["id"]]["up"] is False

    detail = await client.get(f"/api/v1/devices/{online['id']}/status")
    assert detail.status_code == 200
    assert detail.json()["up"] is True


async def test_v1_device_host_metrics_matches_host_by_address(
    client: AsyncClient, monkeypatch
):
    site = await create_site(client)
    device = await create_device(client, site["id"])
    seen: list[str] = []
    range_calls: list[tuple[str, int]] = []

    async def fake_query_range(
        expression: str, *, start, end, step_seconds: int
    ) -> list[dict]:
        range_calls.append((expression, step_seconds))
        return [
            {
                "metric": {
                    "hostname": "MGKKPC-01",
                    "hardware": "AMD Ryzen 5 5600G",
                    "sensor": "Core (Tctl/Tdie)",
                },
                "values": [[1765000000, "55.5"], [1765001800, "57.0"]],
            }
        ]

    async def fake_query(expression: str) -> list[dict]:
        seen.append(expression)
        if expression == "host_info":
            return [
                {"metric": {"hostname": "MGKKPC-01", "ip": "192.0.2.10"}},
                {"metric": {"hostname": "MGKKPC-01", "ip": "10.9.9.9"}},
            ]
        if expression.startswith("host_cpu_temperature_celsius"):
            return [
                {
                    "metric": {
                        "hostname": "MGKKPC-01",
                        "hardware": "AMD Ryzen 5 5600G",
                        "sensor": "Core (Tctl/Tdie)",
                    },
                    "value": [1000, "57.5"],
                }
            ]
        if expression.startswith("host_temperature_celsius"):
            return [
                {
                    "metric": {
                        "hostname": "MGKKPC-01",
                        "hardware": "Nuvoton NCT6687D",
                        "sensor": "System",
                    },
                    "value": [1000, "42"],
                },
                {
                    "metric": {
                        "hostname": "MGKKPC-01",
                        "hardware": "AMD Ryzen 5 5600G",
                        "sensor": "Core (Tctl/Tdie)",
                    },
                    "value": [1000, "57.5"],
                },
            ]
        if expression.startswith("host_hardware_reader_ok"):
            return [{"metric": {"hostname": "MGKKPC-01"}, "value": [1000, "1"]}]
        return [
            {
                "metric": {"hostname": "MGKKPC-01"},
                "value": [1000, "1765000000"],
            }
        ]

    monkeypatch.setattr("app.api.routes.v1.prometheus.query", fake_query)
    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query_range", fake_query_range
    )
    response = await client.get(
        f"/api/v1/devices/{device['id']}/host-metrics",
        params={"range_hours": 168},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert body["hostname"] == "MGKKPC-01"
    assert body["cpu_temperature_celsius"] == pytest.approx(57.5)
    assert body["cpu_sensor"] == "Core (Tctl/Tdie)"
    assert body["reader_ok"] is True
    assert body["last_read_at"] is not None
    assert [item["sensor"] for item in body["sensors"]] == [
        "Core (Tctl/Tdie)",
        "System",
    ]
    assert body["range_seconds"] == 168 * 3600
    assert body["step_seconds"] == 1800
    assert body["cpu_history"] == [
        {"t": 1765000000.0, "value": 55.5},
        {"t": 1765001800.0, "value": 57.0},
    ]
    assert seen[0] == "host_info"
    assert 'hostname="MGKKPC-01"' in seen[1]
    assert range_calls[0][1] == 1800
    assert 'hostname="MGKKPC-01"' in range_calls[0][0]


async def test_v1_device_host_metrics_ignores_other_hosts(
    client: AsyncClient, monkeypatch
):
    site = await create_site(client)
    device = await create_device(client, site["id"])
    seen: list[str] = []

    async def fake_query(expression: str) -> list[dict]:
        seen.append(expression)
        return [
            {
                "metric": {"hostname": "OTHER-PC", "ip": "198.51.100.9"},
                "value": [1000, "1"],
            }
        ]

    monkeypatch.setattr("app.api.routes.v1.prometheus.query", fake_query)
    response = await client.get(f"/api/v1/devices/{device['id']}/host-metrics")

    assert response.status_code == 200
    assert response.json()["available"] is False
    assert seen == ["host_info"]


async def test_v1_device_host_metrics_tolerates_prometheus_outage(
    client: AsyncClient, monkeypatch
):
    site = await create_site(client)
    device = await create_device(client, site["id"])

    async def failing_query(expression: str) -> list[dict]:
        raise prometheus.PrometheusError("down")

    monkeypatch.setattr("app.api.routes.v1.prometheus.query", failing_query)
    response = await client.get(f"/api/v1/devices/{device['id']}/host-metrics")

    assert response.status_code == 200
    assert response.json() == {
        "available": False,
        "hostname": None,
        "cpu_temperature_celsius": None,
        "cpu_hardware": None,
        "cpu_sensor": None,
        "reader_ok": None,
        "last_read_at": None,
        "sensors": [],
        "range_seconds": None,
        "step_seconds": None,
        "cpu_history": [],
    }


async def test_v1_device_metrics_converts_units(client: AsyncClient, monkeypatch):
    site = await create_site(client)
    device = await create_device(client, site["id"])
    calls: list[str] = []

    async def fake_query_range(
        expression: str,
        *,
        start,
        end,
        step_seconds: int,
    ) -> list[dict]:
        calls.append(expression)
        value = "0.012" if "ping_latency_seconds" in expression else "25"
        return [{"values": [[1000, value]]}]

    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query_range", fake_query_range
    )
    response = await client.get(f"/api/v1/devices/{device['id']}/metrics")

    assert response.status_code == 200
    body = response.json()
    assert body["latency"][0]["value"] == pytest.approx(12)
    assert body["packet_loss_percent"][0]["value"] == pytest.approx(25)
    assert len(calls) == 2


async def test_v1_cpu_metric_uses_instant_sample_not_downsampled_end(
    client: AsyncClient, monkeypatch
):
    site = await create_site(client)
    device = await create_device(client, site["id"], name="cpu-device")

    async def fake_range(expression: str, *, start, end, step_seconds):
        return [{"values": [[1000, "2"], [1001, "7"]]}]

    async def fake_query(expression: str):
        assert "device_cpu_usage_percent" in expression
        return [{"value": [datetime.now(UTC).timestamp(), "37"]}]

    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query_range", fake_range
    )
    monkeypatch.setattr("app.api.routes.v1.prometheus.query", fake_query)

    response = await client.get(
        f"/api/v1/devices/{device['id']}/metrics/cpu",
        params={"range_hours": 24},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["current"] == 37
    assert [point["value"] for point in body["points"]] == [2, 7]
    assert body["stale"] is False
    assert body["observed_at"] is not None


async def test_v1_cpu_metric_marks_old_instant_sample_stale(
    client: AsyncClient, monkeypatch
):
    site = await create_site(client)
    device = await create_device(client, site["id"], name="stale-device")

    async def fake_range(expression: str, *, start, end, step_seconds):
        return [{"values": [[1000, "91"]]}]

    async def fake_query(expression: str):
        return [{"value": [1000, "91"]}]

    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query_range", fake_range
    )
    monkeypatch.setattr("app.api.routes.v1.prometheus.query", fake_query)

    response = await client.get(
        f"/api/v1/devices/{device['id']}/metrics/cpu"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["current"] == 91
    assert body["stale"] is True
    assert body["observed_at"] == "1970-01-01T00:16:40Z"


async def test_v1_device_health_series(client: AsyncClient, monkeypatch):
    site = await create_site(client)
    device = await create_device(client, site["id"], name="health-device")
    calls: list[str] = []

    async def fake_query_range(
        expression: str,
        *,
        start,
        end,
        step_seconds: int,
    ) -> list[dict]:
        calls.append(expression)
        if "cpu" in expression:
            value = "41.5"
        elif "memory" in expression:
            value = "62"
        else:
            value = "45"
        return [{"values": [[1000, value]]}]

    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query_range", fake_query_range
    )
    response = await client.get(f"/api/v1/devices/{device['id']}/health")

    assert response.status_code == 200
    body = response.json()
    assert body["cpu_usage_percent"][0]["value"] == pytest.approx(41.5)
    assert body["memory_utilization_percent"][0]["value"] == pytest.approx(62)
    assert body["temperature_celsius"][0]["value"] == pytest.approx(45)
    assert len(calls) == 3
    assert all('device="health-device"' in call for call in calls)


async def test_v1_interface_list_override_and_metrics(
    client: AsyncClient, session, monkeypatch
):
    site = await create_site(client)
    device_payload = await create_device(
        client, site["id"], device_type="switch"
    )
    device = await session.scalar(
        select(Device).where(Device.public_id == device_payload["id"])
    )
    assert device is not None
    interface = NetworkInterface(
        device_id=device.id,
        if_index=2,
        name="eth0",
        description="uplink",
        admin_status=1,
        oper_status=1,
        speed_bps=0,
    )
    session.add(interface)
    await session.commit()

    listed = await client.get(f"/api/v1/devices/{device_payload['id']}/interfaces")
    assert listed.status_code == 200
    assert listed.json()[0]["name"] == "eth0"
    interface_id = listed.json()[0]["id"]

    updated = await client.patch(
        f"/api/v1/devices/{device_payload['id']}/interfaces/{interface_id}",
        json={"speed_override_bps": 2_500_000_000},
    )
    assert updated.status_code == 200
    assert updated.json()["speed_override_bps"] == 2_500_000_000

    async def fake_query(expression: str):
        if expression.startswith("max_over_time"):
            return [{"value": [1000, "9.5"]}]
        if "utilization" in expression:
            return [{"value": [1000, "25"]}]
        return [{"value": [1000, "1.5"]}]

    monkeypatch.setattr("app.api.routes.v1.prometheus.query", fake_query)

    expressions: list[str] = []

    async def fake_query_range(expression: str, *, start, end, step_seconds):
        expressions.append(expression)
        return [{"values": [[1000, "0.5"]]}]

    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query_range", fake_query_range
    )
    metrics = await client.get(
        f"/api/v1/devices/{device_payload['id']}/interfaces/{interface_id}/metrics",
        params={"range_hours": 168, "step_seconds": 1800},
    )
    assert metrics.status_code == 200, metrics.text
    body = metrics.json()
    assert body["range_seconds"] == 168 * 3600
    assert body["in_bits_per_second"][0]["value"] == 0.5
    assert body["out_utilization_percent"][0]["value"] == 0.5
    assert body["summary"]["current_in_bits_per_second"] == 1.5
    assert body["summary"]["peak_in_bits_per_second"] == 9.5
    assert body["summary"]["current_in_utilization_percent"] == 25
    assert "in_utilization" not in body
    assert len(expressions) == 9
    assert all('device="v1-router"' in expression for expression in expressions)
    assert all('interface="eth0"' in expression for expression in expressions)

    invalid_range = await client.get(
        f"/api/v1/devices/{device_payload['id']}/interfaces/{interface_id}/metrics",
        params={"range_hours": 48},
    )
    assert invalid_range.status_code == 422

    async def fake_summary_query(expression: str):
        return [{"metric": {"interface": "eth0"}, "value": [1000, "2.5"]}]

    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query", fake_summary_query
    )
    summary = await client.get(
        f"/api/v1/devices/{device_payload['id']}/interfaces/summary"
    )
    assert summary.status_code == 200
    assert summary.json() == [
        {
            "interface_id": interface_id,
            "interface_name": "eth0",
            "current_in_bits_per_second": 2.5,
            "current_out_bits_per_second": 2.5,
            "in_utilization_percent": 2.5,
            "out_utilization_percent": 2.5,
        }
    ]

    async def fake_bandwidth_range(expression: str, *, start, end, step_seconds):
        return [{"values": [[1000, "2.5"]]}]

    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query_range", fake_bandwidth_range
    )

    async def fake_bandwidth_query(expression: str):
        return [{"value": [1000, "12.5"]}]

    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query", fake_bandwidth_query
    )
    bandwidth = await client.get(
        f"/api/v1/devices/{device_payload['id']}/bandwidth",
        params={"range_hours": 24, "step_seconds": 300},
    )
    assert bandwidth.status_code == 200
    device_body = bandwidth.json()
    assert device_body["device_id"] == device_payload["id"]
    assert device_body["range_seconds"] == 24 * 3600
    assert device_body["in_bits_per_second"] == [{"t": 1000.0, "value": 2.5}]
    assert device_body["summary"]["current_in_bits_per_second"] == 12.5
    assert device_body["summary"]["peak_out_bits_per_second"] == 12.5


async def test_v1_interface_override_can_be_cleared(
    client: AsyncClient, session
):
    site = await create_site(client)
    device_payload = await create_device(client, site["id"])
    device = await session.scalar(
        select(Device).where(Device.public_id == device_payload["id"])
    )
    assert device is not None
    interface = NetworkInterface(
        device_id=device.id,
        if_index=1,
        name="eth0",
        speed_override_bps=1_000_000_000,
    )
    session.add(interface)
    await session.commit()

    cleared = await client.patch(
        f"/api/v1/devices/{device_payload['id']}/interfaces/{interface.id}",
        json={"speed_override_bps": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["speed_override_bps"] is None

    rejected = await client.patch(
        f"/api/v1/devices/{device_payload['id']}/interfaces/{interface.id}",
        json={"speed_override_bps": 0},
    )
    assert rejected.status_code == 422


async def test_v1_bandwidth_returns_502_when_prometheus_fails(
    client: AsyncClient, session, monkeypatch
):
    site = await create_site(client)
    device_payload = await create_device(client, site["id"])
    device = await session.scalar(
        select(Device).where(Device.public_id == device_payload["id"])
    )
    assert device is not None
    interface = NetworkInterface(device_id=device.id, if_index=1, name="eth0")
    session.add(interface)
    await session.commit()

    async def failing_query(*_args, **_kwargs):
        raise prometheus.PrometheusError("down")

    monkeypatch.setattr("app.api.routes.v1.prometheus.query", failing_query)
    monkeypatch.setattr(
        "app.api.routes.v1.prometheus.query_range", failing_query
    )

    summary = await client.get(
        f"/api/v1/devices/{device_payload['id']}/interfaces/summary"
    )
    assert summary.status_code == 502
    device_bandwidth = await client.get(
        f"/api/v1/devices/{device_payload['id']}/bandwidth"
    )
    assert device_bandwidth.status_code == 502
    interface_metrics = await client.get(
        f"/api/v1/devices/{device_payload['id']}/interfaces/{interface.id}/metrics"
    )
    assert interface_metrics.status_code == 502


async def test_v1_rejects_missing_parent_and_self_parent(client: AsyncClient):
    site = await create_site(client)
    missing_parent = await client.post(
        "/api/v1/devices",
        json={
            "site_id": site["id"],
            "name": "missing-parent",
            "ip_address": "192.0.2.30",
            "parent_device_id": "00000000-0000-0000-0000-000000000001",
        },
    )
    assert missing_parent.status_code == 422

    device = await create_device(client, site["id"])
    self_parent = await client.patch(
        f"/api/v1/devices/{device['id']}",
        json={"parent_device_id": device["id"]},
    )
    assert self_parent.status_code == 422


async def test_v1_rejects_multi_device_parent_cycles(client: AsyncClient):
    site = await create_site(client)
    root = await create_device(client, site["id"], name="cycle-root")
    middle = await create_device(
        client, site["id"], name="cycle-middle", parent_device_id=root["id"]
    )
    leaf = await create_device(
        client, site["id"], name="cycle-leaf", parent_device_id=middle["id"]
    )

    cycle = await client.patch(
        f"/api/v1/devices/{root['id']}",
        json={"parent_device_id": leaf["id"]},
    )
    assert cycle.status_code == 422
    assert "cycle" in cycle.json()["detail"].lower()

    moved = await client.patch(
        f"/api/v1/devices/{leaf['id']}",
        json={"parent_device_id": root["id"]},
    )
    assert moved.status_code == 200


async def test_v1_cisco_collector_filter_and_restconf_validation(
    client: AsyncClient, monkeypatch
):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    site = await create_site(client)
    device = await create_device(
        client, site["id"], name="cisco-edge", collector="cisco"
    )

    listed = await client.get(
        "/api/v1/devices", params={"collector": "cisco"}
    )
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [device["id"]]

    invalid = await client.patch(
        f"/api/v1/devices/{device['id']}",
        json={"check_type": "restconf", "credential_profile_id": None},
    )
    assert invalid.status_code == 422

    profile = await client.post(
        "/api/credential-profiles",
        json={
            "name": "Cisco RESTCONF",
            "credential_type": "cisco_restconf",
            "username": "monitor",
            "secret": "restconf-password",
        },
    )
    assert profile.status_code == 201

    valid = await client.patch(
        f"/api/v1/devices/{device['id']}",
        json={
            "check_type": "restconf",
            "credential_profile_id": profile.json()["id"],
        },
    )
    assert valid.status_code == 200
    assert valid.json()["check_type"] == "restconf"

    mismatched = await client.patch(
        f"/api/v1/devices/{device['id']}",
        json={"collector": "mikrotik"},
    )
    assert mismatched.status_code == 422

    bad_collector = await client.get(
        "/api/v1/devices", params={"collector": "junos"}
    )
    assert bad_collector.status_code == 422


async def test_v1_device_neighbors_endpoint(client: AsyncClient, session):
    site = await create_site(client)
    payload = await create_device(
        client, site["id"], name="cisco-switch", collector="cisco"
    )
    device = await session.scalar(
        select(Device).where(Device.public_id == payload["id"])
    )
    assert device is not None
    session.add(
        DeviceNeighbor(
            device_id=device.id,
            protocol="cdp",
            local_interface="GigabitEthernet0/1",
            remote_device="core-sw",
            remote_interface="GigabitEthernet0/24",
            remote_platform="C9300",
            remote_address="192.0.2.2",
            capabilities="switch",
        )
    )
    await session.commit()

    response = await client.get(f"/api/v1/devices/{payload['id']}/neighbors")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["protocol"] == "cdp"
    assert body[0]["local_interface"] == "GigabitEthernet0/1"
    assert body[0]["remote_device"] == "core-sw"

    missing = await client.get(
        "/api/v1/devices/00000000-0000-0000-0000-000000000001/neighbors"
    )
    assert missing.status_code == 404


async def test_v1_device_connectivity_prefers_neighbors_over_macs(
    client: AsyncClient, session
):
    site = await create_site(client)
    payload = await create_device(
        client, site["id"], name="access-sw", collector="cisco"
    )
    device = await session.scalar(
        select(Device).where(Device.public_id == payload["id"])
    )
    assert device is not None
    seen = datetime.now(UTC)
    session.add_all(
        [
            NetworkInterface(
                device_id=device.id,
                if_index=1,
                name="GigabitEthernet0/1",
                admin_status=1,
                oper_status=1,
                speed_bps=1_000_000_000,
            ),
            NetworkInterface(
                device_id=device.id,
                if_index=2,
                name="GigabitEthernet0/2",
                admin_status=1,
                oper_status=1,
                speed_bps=1_000_000_000,
            ),
            NetworkInterface(
                device_id=device.id,
                if_index=3,
                name="GigabitEthernet0/3",
                admin_status=1,
                oper_status=2,
                speed_bps=1_000_000_000,
            ),
            DeviceNeighbor(
                device_id=device.id,
                protocol="lldp",
                local_interface="GigabitEthernet0/1",
                remote_device="core-sw",
                remote_interface="GigabitEthernet1/0/1",
                remote_address="192.0.2.5",
            ),
            MacEntry(
                device_id=device.id,
                vlan_id=10,
                mac="aa:bb:cc:dd:ee:01",
                interface="GigabitEthernet0/1",
                last_seen_at=seen,
            ),
            MacEntry(
                device_id=device.id,
                vlan_id=10,
                mac="aa:bb:cc:dd:ee:02",
                interface="GigabitEthernet0/2",
                last_seen_at=seen,
            ),
        ]
    )
    await session.commit()

    response = await client.get(
        f"/api/v1/devices/{payload['id']}/connectivity"
    )
    assert response.status_code == 200
    by_name = {row["name"]: row for row in response.json()}

    neighbor_row = by_name["GigabitEthernet0/1"]
    assert neighbor_row["oper_status"] == 1
    assert [item["kind"] for item in neighbor_row["attachments"]] == [
        "neighbor"
    ]
    assert neighbor_row["attachments"][0]["remote_name"] == "core-sw"
    assert neighbor_row["attachments"][0]["remote_interface"] == (
        "GigabitEthernet1/0/1"
    )

    mac_row = by_name["GigabitEthernet0/2"]
    assert [item["kind"] for item in mac_row["attachments"]] == ["mac"]
    assert mac_row["attachments"][0]["mac"] == "aa:bb:cc:dd:ee:02"
    assert mac_row["attachments"][0]["vlan_id"] == 10

    assert by_name["GigabitEthernet0/3"]["attachments"] == []

    missing = await client.get(
        "/api/v1/devices/00000000-0000-0000-0000-000000000001/connectivity"
    )
    assert missing.status_code == 404


async def test_v1_topology_maps_links_and_utilization(
    client: AsyncClient, session, monkeypatch
):
    site = await create_site(client)
    core = await create_device(
        client, site["id"], name="core-sw", ip_address="192.0.2.11"
    )
    edge = await create_device(
        client, site["id"], name="edge-sw", ip_address="192.0.2.12"
    )
    core_row = await session.scalar(
        select(Device).where(Device.public_id == core["id"])
    )
    edge_row = await session.scalar(
        select(Device).where(Device.public_id == edge["id"])
    )
    assert core_row is not None and edge_row is not None
    seen = datetime.now(UTC)
    session.add_all(
        [
            TopologyLink(
                link_key="core|edge",
                site_id=core_row.site_id,
                source_device_id=core_row.id,
                target_device_id=edge_row.id,
                source_interface="GigabitEthernet1/0/1",
                target_interface="GigabitEthernet1/0/24",
                protocol="lldp",
                status="active",
                target_name="edge-sw",
                last_seen_at=seen,
            ),
            TopologyLink(
                link_key="edge|?pc12",
                site_id=edge_row.site_id,
                source_device_id=edge_row.id,
                target_device_id=None,
                source_interface="GigabitEthernet1/0/2",
                target_interface=None,
                protocol="cdp",
                status="stale",
                target_name="pc12",
                target_address="192.0.2.50",
                last_seen_at=seen,
            ),
        ]
    )
    await session.commit()

    async def fake_query(expression: str) -> list[dict]:
        if expression == "device_up":
            return [
                {"metric": {"device_id": core["id"]}, "value": [1000, "1"]},
                {"metric": {"device_id": edge["id"]}, "value": [1000, "0"]},
            ]
        value = "0.4" if "in_utilization" in expression else "0.05"
        metric = {
            "device": "core-sw",
            "interface": "GigabitEthernet1/0/1",
            "site": "V1",
        }
        return [{"metric": metric, "value": [1000, value]}]

    monkeypatch.setattr("app.api.routes.v1.prometheus.query", fake_query)
    response = await client.get("/api/v1/topology")
    assert response.status_code == 200
    body = response.json()

    assert body["metrics_available"] is True
    assert {node["name"] for node in body["nodes"]} == {"core-sw", "edge-sw"}
    up = {node["name"]: node["up"] for node in body["nodes"]}
    assert up == {"core-sw": True, "edge-sw": False}

    resolved, unresolved = body["links"]
    assert resolved["source_device_id"] == core["id"]
    assert resolved["target_device_id"] == edge["id"]
    assert resolved["source_interface"] == "GigabitEthernet1/0/1"
    assert resolved["utilization_percent"] == pytest.approx(40)
    assert resolved["status"] == "active"
    assert unresolved["target_device_id"] is None
    assert unresolved["target_name"] == "pc12"
    assert unresolved["target_address"] == "192.0.2.50"
    assert unresolved["status"] == "stale"
    assert unresolved["utilization_percent"] is None


async def test_v1_topology_survives_prometheus_failure(
    client: AsyncClient, session, monkeypatch
):
    site = await create_site(client)
    payload = await create_device(client, site["id"], name="solo-sw")
    row = await session.scalar(
        select(Device).where(Device.public_id == payload["id"])
    )
    assert row is not None
    session.add(
        TopologyLink(
            link_key="solo|?pc12",
            site_id=row.site_id,
            source_device_id=row.id,
            target_device_id=None,
            source_interface="GigabitEthernet1/0/2",
            protocol="lldp",
            status="active",
            target_name="pc12",
            last_seen_at=datetime.now(UTC),
        )
    )
    await session.commit()

    async def failing_query(expression: str) -> list[dict]:
        raise prometheus.PrometheusError("down")

    monkeypatch.setattr("app.api.routes.v1.prometheus.query", failing_query)
    response = await client.get("/api/v1/topology")
    assert response.status_code == 200
    body = response.json()

    assert body["metrics_available"] is False
    assert body["nodes"][0]["up"] is None
    assert body["links"][0]["utilization_percent"] is None


async def _wait_for_identity(agent: object) -> None:
    engine = hlapi.SnmpEngine()
    try:
        target = await hlapi.UdpTransportTarget.create(
            (agent.host, agent.port), timeout=0.5, retries=0
        )
        for _ in range(20):
            indication, error_status, _, _ = await hlapi.get_cmd(
                engine,
                hlapi.CommunityData(agent.community, mpModel=1),
                target,
                hlapi.ContextData(),
                hlapi.ObjectType(hlapi.ObjectIdentity("1.3.6.1.2.1.1.2.0")),
            )
            if not indication and not error_status:
                return
            await asyncio.sleep(0.25)
    finally:
        engine.close_dispatcher()
    raise AssertionError("snmpsim did not answer the identity probe")


def _unused_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def test_v1_auto_detects_profile_from_recorded_walk(
    client: AsyncClient, snmpsim_agent, monkeypatch
):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    agent = snmpsim_agent("cisco-iosxe.snmprec")
    await _wait_for_identity(agent)
    site = await create_site(client)
    credential = await client.post(
        "/api/credential-profiles",
        json={
            "name": "Detected SNMP",
            "credential_type": "snmp_v2c",
            "secret": agent.community,
            "port": agent.port,
        },
    )
    assert credential.status_code == 201

    device = await create_device(
        client,
        site["id"],
        name="detected-edge",
        ip_address=agent.host,
        check_type="snmp",
        credential_profile_id=credential.json()["id"],
    )

    assert device["profile"] == "cisco-iosxe"
    assert device["profile_pinned"] is False
    assert device["basic_metrics_only"] is False


async def test_v1_unknown_snmp_device_falls_back_to_baseline(
    client: AsyncClient, monkeypatch
):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PROFILE_DETECTION_TIMEOUT_SECONDS", "0.1")
    site = await create_site(client)
    credential = await client.post(
        "/api/credential-profiles",
        json={
            "name": "Unreachable SNMP",
            "credential_type": "snmp_v2c",
            "secret": "public",
            "port": _unused_udp_port(),
        },
    )
    assert credential.status_code == 201

    device = await create_device(
        client,
        site["id"],
        name="unknown-edge",
        ip_address="127.0.0.1",
        check_type="snmp",
        credential_profile_id=credential.json()["id"],
    )

    assert device["profile"] == "generic-snmp"
    assert device["profile_pinned"] is False
    assert device["basic_metrics_only"] is True


async def test_v1_profile_coverage_groups_devices(
    client: AsyncClient, monkeypatch
):
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    site = await create_site(client)
    credential = await client.post(
        "/api/credential-profiles",
        json={
            "name": "Coverage SNMP",
            "credential_type": "snmp_v2c",
            "secret": "public",
        },
    )
    assert credential.status_code == 201
    credential_id = credential.json()["id"]

    ping_only = await create_device(client, site["id"], name="ping-only")
    baseline = await create_device(
        client,
        site["id"],
        name="baseline",
        check_type="snmp",
        credential_profile_id=credential_id,
        profile="generic-snmp",
    )
    vendor = await create_device(
        client,
        site["id"],
        name="vendor",
        check_type="snmp",
        credential_profile_id=credential_id,
        profile="cisco-iosxe",
    )
    unknown = await create_device(
        client,
        site["id"],
        name="unknown-vendor",
        check_type="snmp",
        credential_profile_id=credential_id,
        profile="lab-vendor",
    )

    response = await client.get("/api/v1/profiles/coverage")

    assert response.status_code == 200
    body = response.json()
    entries = {entry["name"]: entry for entry in body["profiles"]}
    assert entries["generic-snmp"]["known"] is True
    assert entries["generic-snmp"]["device_count"] == 1
    assert entries["cisco-iosxe"]["known"] is True
    assert entries["cisco-iosxe"]["device_count"] == 1
    assert entries["lab-vendor"]["known"] is False
    assert entries["lab-vendor"]["device_count"] == 1
    assert [item["name"] for item in entries["lab-vendor"]["devices"]] == [
        "unknown-vendor"
    ]
    assert [item["device_id"] for item in body["unassigned"]] == [
        ping_only["id"]
    ]
    assert [item["device_id"] for item in body["basic_metrics_only"]] == [
        baseline["id"]
    ]
    assert vendor["basic_metrics_only"] is False
    assert unknown["basic_metrics_only"] is False
