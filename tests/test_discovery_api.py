"""API tests for discovery subnets, scans, and the candidate review queue."""

from datetime import UTC, datetime

import pytest
from app.models import CredentialProfile, Device, DiscoveryCandidate
from cryptography.fernet import Fernet
from httpx import AsyncClient
from sqlalchemy import select


@pytest.fixture
def encryption_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode()
    )


async def _site(client: AsyncClient, code: str = "LAB") -> dict:
    response = await client.post(
        "/api/sites", json={"code": code, "name": f"{code} site"}
    )
    assert response.status_code == 201
    return response.json()


async def _snmp_profile(client: AsyncClient, name: str = "Lab SNMP") -> dict:
    response = await client.post(
        "/api/credential-profiles",
        json={
            "name": name,
            "credential_type": "snmp_v2c",
            "secret": "readonly-community",
        },
    )
    assert response.status_code == 201
    return response.json()


async def _subnet(
    client: AsyncClient,
    site_id: int,
    credential_profile_id: int,
    cidr: str = "192.168.50.0/29",
) -> dict:
    response = await client.post(
        "/api/discovery/subnets",
        json={
            "site_id": site_id,
            "cidr": cidr,
            "credential_profile_ids": [credential_profile_id],
            "scan_interval_seconds": 120,
            "ping_rate_pps": 20,
            "snmp_rate_pps": 5,
            "ping_timeout_ms": 500,
            "snmp_timeout_seconds": 1.5,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _candidate(site_id: int, **overrides: object) -> DiscoveryCandidate:
    values: dict[str, object] = {
        "site_id": site_id,
        "ip_address": "192.168.50.10",
        "mac": "aa:bb:cc:dd:ee:10",
        "sys_name": "lab-sw1",
        "sys_descr": "Cisco IOS XE Software",
        "sys_object_id": "1.3.6.1.4.1.9.1.2494",
        "vendor": "Cisco",
        "model": "C9300-48P",
        "os_family": "iosxe",
        "os_version": "17.9.4",
        "device_type": "switch",
        "detected_profile": "cisco-iosxe",
        "profile_matched": True,
        "state": "pending",
    }
    values.update(overrides)
    return DiscoveryCandidate(**values)


async def test_subnet_crud_and_guardrails(
    client: AsyncClient, encryption_key
) -> None:
    site = await _site(client)
    profile = await _snmp_profile(client)
    subnet = await _subnet(client, site["id"], profile["id"])

    assert subnet["cidr"] == "192.168.50.0/29"
    assert subnet["site"]["code"] == "LAB"
    assert subnet["enabled"] is True
    assert subnet["credentials"] == [
        {
            "credential_profile_id": profile["id"],
            "priority": 0,
            "credential_profile": {
                "id": profile["id"],
                "name": "Lab SNMP",
                "credential_type": "snmp_v2c",
            },
        }
    ]

    duplicate = await client.post(
        "/api/discovery/subnets",
        json={
            "site_id": site["id"],
            "cidr": "192.168.50.0/29",
            "credential_profile_ids": [profile["id"]],
        },
    )
    assert duplicate.status_code == 409

    public = await client.post(
        "/api/discovery/subnets",
        json={
            "site_id": site["id"],
            "cidr": "8.8.8.0/30",
            "credential_profile_ids": [profile["id"]],
        },
    )
    assert public.status_code == 422
    assert "private" in public.text

    ssh_profile = await client.post(
        "/api/credential-profiles",
        json={
            "name": "Lab SSH",
            "credential_type": "ssh",
            "username": "monitor",
            "secret": "read-only-password",
        },
    )
    assert ssh_profile.status_code == 201
    wrong_credential = await client.post(
        "/api/discovery/subnets",
        json={
            "site_id": site["id"],
            "cidr": "192.168.60.0/29",
            "credential_profile_ids": [ssh_profile.json()["id"]],
        },
    )
    assert wrong_credential.status_code == 422
    assert "SNMP" in wrong_credential.text

    updated = await client.patch(
        f"/api/discovery/subnets/{subnet['id']}",
        json={"enabled": False, "scan_interval_seconds": 300},
    )
    assert updated.status_code == 200
    assert updated.json()["enabled"] is False
    assert updated.json()["scan_interval_seconds"] == 300

    listed = await client.get("/api/discovery/subnets")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    deleted = await client.delete(f"/api/discovery/subnets/{subnet['id']}")
    assert deleted.status_code == 204
    assert (await client.get("/api/discovery/subnets")).json()["total"] == 0


async def test_scan_run_lifecycle(client: AsyncClient, encryption_key) -> None:
    site = await _site(client)
    profile = await _snmp_profile(client)
    subnet = await _subnet(client, site["id"], profile["id"])

    first = await client.post(f"/api/discovery/subnets/{subnet['id']}/scan")
    assert first.status_code == 202
    run = first.json()
    assert run["status"] == "queued"
    assert run["subnet_id"] == subnet["id"]
    assert run["requested_by"]

    second = await client.post(f"/api/discovery/subnets/{subnet['id']}/scan")
    assert second.status_code == 409

    listed = await client.get(
        "/api/discovery/runs", params={"subnet_id": subnet["id"]}
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    cancelled = await client.post(f"/api/discovery/runs/{run['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["finished_at"] is not None

    again = await client.post(f"/api/discovery/subnets/{subnet['id']}/scan")
    assert again.status_code == 202

    summary = await client.get("/api/discovery/summary")
    assert summary.status_code == 200
    assert summary.json()["subnets"] == 1
    assert summary.json()["active_runs"] == 1
    assert summary.json()["latest_run"]["id"] == again.json()["id"]


async def test_candidate_review_approve_and_ignore(
    client: AsyncClient, session, encryption_key
) -> None:
    site = await _site(client)
    profile = await _snmp_profile(client)
    candidate = _candidate(site["id"], credential_profile_id=profile["id"])
    session.add(candidate)
    await session.commit()

    pending = await client.get(
        "/api/discovery/candidates", params={"state": "pending"}
    )
    assert pending.status_code == 200
    assert pending.json()["total"] == 1
    assert pending.json()["items"][0]["ip_address"] == "192.168.50.10"

    found = await client.get(
        "/api/discovery/candidates", params={"q": "lab-sw"}
    )
    assert found.json()["total"] == 1

    approved = await client.post(
        f"/api/discovery/candidates/{candidate.id}/approve", json={}
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["state"] == "approved"
    assert body["device_id"] is not None
    assert body["reviewed_at"] is not None

    device = await session.scalar(
        select(Device).where(Device.id == body["device_id"])
    )
    assert device is not None
    assert device.name == "lab-sw1"
    assert str(device.mgmt_ip) == "192.168.50.10"
    assert device.check_type.value == "snmp"
    assert device.collector.value == "cisco"
    assert device.profile == "cisco-iosxe"
    assert device.device_type.value == "switch"
    assert device.os_family.value == "iosxe"
    assert device.vendor == "cisco"
    assert device.credential_profile_id == profile["id"]
    assert device.basic_metrics_only is False

    again = await client.post(
        f"/api/discovery/candidates/{candidate.id}/approve", json={}
    )
    assert again.status_code == 409

    duplicate_name = _candidate(
        site["id"],
        ip_address="192.168.50.11",
        mac="aa:bb:cc:dd:ee:11",
        credential_profile_id=profile["id"],
        state="needs_profile",
    )
    session.add(duplicate_name)
    await session.commit()
    duplicate_id = duplicate_name.id
    conflict = await client.post(
        f"/api/discovery/candidates/{duplicate_id}/approve", json={}
    )
    assert conflict.status_code == 409

    ignored = await client.post(
        f"/api/discovery/candidates/{duplicate_id}/ignore",
        json={"note": "printer, not network gear"},
    )
    assert ignored.status_code == 200
    assert ignored.json()["state"] == "ignored"
    assert ignored.json()["note"] == "printer, not network gear"

    summary = await client.get("/api/discovery/summary")
    assert summary.json()["approved"] == 1
    assert summary.json()["ignored"] == 1


async def test_unknown_candidate_defaults_to_ping_only(
    client: AsyncClient, session, encryption_key
) -> None:
    site = await _site(client, "REMOTE")
    unknown = _candidate(
        site["id"],
        ip_address="192.168.70.20",
        mac="aa:bb:cc:dd:ee:20",
        sys_name=None,
        sys_descr="Linux labhost",
        sys_object_id=None,
        vendor=None,
        model=None,
        os_family=None,
        os_version=None,
        device_type=None,
        detected_profile="generic-snmp",
        profile_matched=False,
    )
    session.add(unknown)
    await session.commit()

    approved = await client.post(
        f"/api/discovery/candidates/{unknown.id}/approve",
        json={"name": "labhost", "check_type": "ping_only"},
    )
    assert approved.status_code == 200, approved.text
    device = await session.scalar(
        select(Device).where(Device.id == approved.json()["device_id"])
    )
    assert device is not None
    assert device.check_type.value == "ping_only"
    assert device.credential_profile_id is None
    assert device.profile is None
    assert device.basic_metrics_only is True

    missing_credential = _candidate(
        site["id"],
        ip_address="192.168.70.21",
        mac="aa:bb:cc:dd:ee:21",
        detected_profile=None,
        profile_matched=False,
    )
    session.add(missing_credential)
    await session.commit()
    missing_id = missing_credential.id
    rejected = await client.post(
        f"/api/discovery/candidates/{missing_id}/approve",
        json={"check_type": "snmp"},
    )
    assert rejected.status_code == 422
    assert "requires a credential profile" in rejected.text


async def test_approve_rejects_unsupported_profiles(
    client: AsyncClient, session, encryption_key
) -> None:
    site = await _site(client, "LAB2")
    profile = await _snmp_profile(client, "Lab SNMP 2")
    ssh_profile = await client.post(
        "/api/credential-profiles",
        json={
            "name": "Lab SSH 2",
            "credential_type": "ssh",
            "username": "monitor",
            "secret": "read-only-password",
        },
    )
    assert ssh_profile.status_code == 201
    candidate = _candidate(
        site["id"],
        ip_address="192.168.80.10",
        mac="aa:bb:cc:dd:ee:30",
        credential_profile_id=profile["id"],
    )
    session.add(candidate)
    await session.commit()

    wrong_credential = await client.post(
        f"/api/discovery/candidates/{candidate.id}/approve",
        json={"ssh_credential_profile_id": profile["id"]},
    )
    assert wrong_credential.status_code == 422

    wrong_ssh = await client.post(
        f"/api/discovery/candidates/{candidate.id}/approve",
        json={"ssh_credential_profile_id": ssh_profile.json()["id"]},
    )
    assert wrong_ssh.status_code == 200
    device = await session.scalar(
        select(Device).where(Device.id == wrong_ssh.json()["device_id"])
    )
    assert device is not None
    assert device.ssh_credential_profile_id == ssh_profile.json()["id"]

    restored = await session.get(DiscoveryCandidate, candidate.id)
    assert restored is not None
    assert restored.reviewed_at is not None
    assert restored.reviewed_at <= datetime.now(UTC)
    assert (
        await session.scalar(
            select(CredentialProfile).where(
                CredentialProfile.id == profile["id"]
            )
        )
        is not None
    )
