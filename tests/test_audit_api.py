"""Audit log records operator and admin changes and stays admin-only."""

from datetime import UTC, datetime

from app.models import AlertEvent
from conftest import TEST_VIEWER_TOKEN
from cryptography.fernet import Fernet
from httpx import AsyncClient

VIEWER_AUTH = {"Authorization": f"Bearer {TEST_VIEWER_TOKEN}"}


async def test_device_changes_are_recorded_with_actor(
    client: AsyncClient,
) -> None:
    site = (
        await client.post("/api/v1/sites", json={"code": "HQ", "name": "Headquarters"})
    ).json()
    device = (
        await client.post(
            "/api/v1/devices",
            json={
                "site_id": site["id"],
                "name": "core-rtr1",
                "ip_address": "192.0.2.10",
                "collector": "cisco",
            },
        )
    ).json()
    await client.patch(
        f"/api/v1/devices/{device['id']}", json={"name": "core-rtr1-renamed"}
    )

    response = await client.get("/api/v1/audit-log", params={"target_type": "device"})
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["action"] for item in items] == ["device.update", "device.create"]
    assert {item["actor_username"] for item in items} == {"admin"}
    assert {item["actor_role"] for item in items} == {"admin"}
    assert items[0]["target_id"] == device["id"]
    assert items[1]["details"] == {
        "name": "core-rtr1",
        "ip_address": "192.0.2.10",
        "collector": "cisco",
        "check_type": "ping_only",
    }
    assert items[0]["details"] == {"fields": ["name"]}


async def test_alert_acknowledgement_is_recorded(client: AsyncClient, session) -> None:
    from conftest import TEST_OPERATOR_TOKEN

    alert = AlertEvent(
        fingerprint="fp-audit",
        alertname="DeviceDown",
        device_name="core-rtr1",
        site="HQ",
        severity="critical",
        status="firing",
        starts_at=datetime(2026, 11, 16, 9, 0, tzinfo=UTC),
    )
    session.add(alert)
    await session.commit()

    response = await client.post(
        f"/api/v1/alerts/{alert.public_id}/ack",
        json={"acknowledged_by": "netops"},
        headers={"Authorization": f"Bearer {TEST_OPERATOR_TOKEN}"},
    )
    assert response.status_code == 200
    assert response.json()["acknowledged_by"] == "netops"

    audit = await client.get("/api/v1/audit-log", params={"action": "alert.acknowledge"})
    items = audit.json()["items"]
    assert len(items) == 1
    assert items[0]["actor_username"] == "operator"
    assert items[0]["actor_role"] == "operator"
    assert items[0]["target_id"] == str(alert.public_id)
    assert items[0]["details"] == {"alertname": "DeviceDown", "device": "core-rtr1"}


async def test_credential_audit_details_never_contain_secrets(
    client: AsyncClient, monkeypatch
) -> None:
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    created = await client.post(
        "/api/credential-profiles",
        json={
            "name": "Lab SNMP",
            "credential_type": "snmp_v2c",
            "secret": "readonly-community",
        },
    )
    assert created.status_code == 201

    response = await client.get(
        "/api/v1/audit-log", params={"action": "profile.create"}
    )
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["details"] == {
        "name": "Lab SNMP",
        "type": "snmp_v2c",
    }
    assert "readonly-community" not in response.text


async def test_audit_log_is_admin_only(client: AsyncClient) -> None:
    response = await client.get("/api/v1/audit-log", headers=VIEWER_AUTH)

    assert response.status_code == 403


async def test_audit_log_filters_and_paginates(client: AsyncClient) -> None:
    await client.post("/api/v1/sites", json={"code": "HQ", "name": "Headquarters"})
    await client.post("/api/v1/sites", json={"code": "BR1", "name": "Branch"})

    first = await client.get(
        "/api/v1/audit-log", params={"action": "site.create", "limit": 1}
    )
    page = first.json()
    assert page["total"] == 2
    assert len(page["items"]) == 1

    second = await client.get(
        "/api/v1/audit-log",
        params={"action": "site.create", "limit": 1, "offset": 1},
    )
    assert second.json()["items"][0]["id"] != page["items"][0]["id"]

    unknown = await client.get("/api/v1/audit-log", params={"actor": "nobody"})
    assert unknown.json() == {"items": [], "total": 0, "limit": 50, "offset": 0}
