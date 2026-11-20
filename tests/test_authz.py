"""Authentication middleware and role matrix across the whole HTTP API."""

import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from app.db.session import get_session
from app.main import app
from conftest import (
    TEST_ADMIN_TOKEN,
    TEST_OPERATOR_TOKEN,
    TEST_VIEWER_TOKEN,
    TEST_WEBHOOK_TOKEN,
)
from httpx import ASGITransport, AsyncClient

ROLE = {
    "viewer": TEST_VIEWER_TOKEN,
    "operator": TEST_OPERATOR_TOKEN,
    "admin": TEST_ADMIN_TOKEN,
}

ROUTE_ROLES: dict[tuple[str, str], str] = {
    ("GET", "/api/sites"): "viewer",
    ("GET", "/api/sites/{site_id}"): "viewer",
    ("POST", "/api/sites"): "admin",
    ("PATCH", "/api/sites/{site_id}"): "admin",
    ("DELETE", "/api/sites/{site_id}"): "admin",
    ("GET", "/api/v1/profiles/coverage"): "viewer",
    ("GET", "/api/v1/sites"): "viewer",
    ("GET", "/api/v1/sites/{site_id}"): "viewer",
    ("POST", "/api/v1/sites"): "admin",
    ("PATCH", "/api/v1/sites/{site_id}"): "admin",
    ("DELETE", "/api/v1/sites/{site_id}"): "admin",
    ("GET", "/api/v1/groups"): "viewer",
    ("GET", "/api/v1/groups/{group_id}"): "viewer",
    ("POST", "/api/v1/groups"): "admin",
    ("PATCH", "/api/v1/groups/{group_id}"): "admin",
    ("DELETE", "/api/v1/groups/{group_id}"): "admin",
    ("GET", "/api/v1/devices"): "viewer",
    ("GET", "/api/v1/devices/status"): "viewer",
    ("GET", "/api/v1/topology"): "viewer",
    ("GET", "/api/v1/devices/{device_id}"): "viewer",
    ("GET", "/api/v1/devices/{device_id}/status"): "viewer",
    ("GET", "/api/v1/devices/{device_id}/interfaces"): "viewer",
    ("GET", "/api/v1/devices/{device_id}/neighbors"): "viewer",
    ("GET", "/api/v1/devices/{device_id}/connectivity"): "viewer",
    ("GET", "/api/v1/devices/{device_id}/interfaces/summary"): "viewer",
    ("GET", "/api/v1/devices/{device_id}/bandwidth"): "viewer",
    (
        "GET",
        "/api/v1/devices/{device_id}/interfaces/{interface_id}/metrics",
    ): "viewer",
    ("GET", "/api/v1/devices/{device_id}/metrics"): "viewer",
    ("POST", "/api/v1/devices"): "operator",
    ("PATCH", "/api/v1/devices/{device_id}"): "operator",
    ("PATCH", "/api/v1/devices/{device_id}/interfaces/{interface_id}"): "operator",
    ("DELETE", "/api/v1/devices/{device_id}"): "admin",
    ("GET", "/api/v1/alerts"): "viewer",
    ("POST", "/api/v1/alerts/{alert_id}/ack"): "operator",
    ("GET", "/api/v1/maintenance-windows"): "viewer",
    ("POST", "/api/v1/maintenance-windows"): "operator",
    ("PATCH", "/api/v1/maintenance-windows/{window_id}"): "operator",
    ("DELETE", "/api/v1/maintenance-windows/{window_id}"): "operator",
    ("GET", "/api/v1/silences"): "viewer",
    ("POST", "/api/v1/silences"): "operator",
    ("DELETE", "/api/v1/silences/{silence_id}"): "operator",
    ("GET", "/api/v1/syslog"): "viewer",
    ("GET", "/api/v1/audit-log"): "admin",
    ("GET", "/api/v1/profiles/files"): "admin",
    ("GET", "/api/v1/profiles/files/{filename}"): "admin",
    ("PUT", "/api/v1/profiles/files/{filename}"): "admin",
    ("DELETE", "/api/v1/profiles/files/{filename}"): "admin",
    ("GET", "/api/device-groups"): "viewer",
    ("GET", "/api/device-groups/{group_id}"): "viewer",
    ("GET", "/api/device-groups/{group_id}/devices"): "viewer",
    ("POST", "/api/device-groups"): "admin",
    ("PATCH", "/api/device-groups/{group_id}"): "admin",
    ("DELETE", "/api/device-groups/{group_id}"): "admin",
    ("POST", "/api/device-groups/{group_id}/devices"): "admin",
    ("DELETE", "/api/device-groups/{group_id}/devices/{device_id}"): "admin",
    ("GET", "/api/credential-profiles"): "admin",
    ("POST", "/api/credential-profiles"): "admin",
    ("PATCH", "/api/credential-profiles/{profile_id}"): "admin",
    ("DELETE", "/api/credential-profiles/{profile_id}"): "admin",
    ("GET", "/api/devices/status"): "viewer",
    ("GET", "/api/devices/fingerprint"): "operator",
    ("GET", "/api/discovery/subnets"): "viewer",
    ("POST", "/api/discovery/subnets"): "admin",
    ("PATCH", "/api/discovery/subnets/{subnet_id}"): "admin",
    ("DELETE", "/api/discovery/subnets/{subnet_id}"): "admin",
    ("POST", "/api/discovery/subnets/{subnet_id}/scan"): "operator",
    ("GET", "/api/discovery/runs"): "viewer",
    ("GET", "/api/discovery/runs/{run_id}"): "viewer",
    ("POST", "/api/discovery/runs/{run_id}/cancel"): "operator",
    ("GET", "/api/discovery/candidates"): "viewer",
    ("GET", "/api/discovery/candidates/{candidate_id}"): "viewer",
    ("POST", "/api/discovery/candidates/{candidate_id}/approve"): "operator",
    ("POST", "/api/discovery/candidates/{candidate_id}/ignore"): "operator",
    ("GET", "/api/discovery/summary"): "viewer",
    ("GET", "/api/devices"): "viewer",
    ("GET", "/api/devices/{device_id}"): "viewer",
    ("GET", "/api/devices/{device_id}/interfaces"): "viewer",
    ("GET", "/api/devices/{device_id}/interfaces/{interface_id}/metrics"): "viewer",
    ("GET", "/api/devices/{device_id}/metrics"): "viewer",
    ("POST", "/api/devices"): "operator",
    ("PATCH", "/api/devices/{device_id}"): "operator",
    ("PATCH", "/api/devices/{device_id}/interfaces/{interface_id}"): "operator",
    ("DELETE", "/api/devices/{device_id}"): "admin",
}

UUID_PARAMS = {"device_id", "group_id", "site_id", "alert_id", "window_id"}


def _url(path: str) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if path.startswith("/api/v1/") and name in UUID_PARAMS:
            return "00000000-0000-0000-0000-000000000000"
        if name == "silence_id":
            return "missing-silence"
        return "1"

    url = re.sub(r"\{([^}]+)\}", replace, path)
    if path == "/api/devices/fingerprint":
        url += "?ip=127.0.0.1"
    return url


def _openapi_routes() -> set[tuple[str, str]]:
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api") and path != "/api/health"
        for method in operations
    }


def test_role_matrix_covers_every_documented_route() -> None:
    documented = _openapi_routes()
    webhook = ("POST", "/api/v1/alerts/webhook")

    assert webhook in documented
    assert documented - {webhook} == set(ROUTE_ROLES)


@pytest.fixture
async def raw_client(session) -> AsyncIterator[AsyncClient]:
    async def override_get_session():
        yield session

    app.dependency_overrides[get_session] = override_get_session
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.pop(get_session, None)


async def test_public_operational_endpoints_need_no_token(
    raw_client: AsyncClient,
) -> None:
    for path in ("/health", "/api/health", "/metrics"):
        assert (await raw_client.get(path)).status_code == 200


async def test_missing_bearer_token_is_rejected(raw_client: AsyncClient) -> None:
    response = await raw_client.get("/api/v1/sites")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_non_bearer_credentials_are_rejected(raw_client: AsyncClient) -> None:
    response = await raw_client.get(
        "/api/v1/sites", headers={"Authorization": "Basic dXNlcjpwYXNz"}
    )

    assert response.status_code == 401


async def test_invalid_token_is_rejected(raw_client: AsyncClient) -> None:
    response = await raw_client.get(
        "/api/v1/sites", headers={"Authorization": "Bearer not-a-token"}
    )

    assert response.status_code == 401


async def test_missing_oidc_configuration_fails_closed(
    raw_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OIDC_ISSUER", raising=False)
    previous = app.state.authenticator
    app.state.authenticator = None
    try:
        response = await raw_client.get(
            "/api/v1/sites", headers={"Authorization": "Bearer any-token"}
        )
    finally:
        app.state.authenticator = previous

    assert response.status_code == 503


async def test_every_route_rejects_anonymous_requests(
    raw_client: AsyncClient,
) -> None:
    failures: list[str] = []
    for method, path in sorted(_openapi_routes()):
        if path == "/api/v1/alerts/webhook":
            continue
        response = await raw_client.request(method, _url(path))
        if response.status_code != 401:
            failures.append(f"{method} {path}: {response.status_code}")

    assert failures == []


async def test_role_matrix_is_enforced_on_every_route(
    raw_client: AsyncClient,
) -> None:
    failures: list[str] = []
    rank = {"viewer": 1, "operator": 2, "admin": 3}
    for (method, path), required in sorted(ROUTE_ROLES.items()):
        for role, token in ROLE.items():
            response = await raw_client.request(
                method,
                _url(path),
                headers={"Authorization": f"Bearer {token}"},
            )
            if rank[role] < rank[required]:
                expected = 403
            else:
                expected = None
            if expected is not None and response.status_code != expected:
                failures.append(
                    f"{method} {path} as {role}: "
                    f"expected {expected}, got {response.status_code}"
                )
            elif expected is None and response.status_code in {401, 403}:
                failures.append(
                    f"{method} {path} as {role}: unexpectedly "
                    f"{response.status_code}"
                )

    assert failures == []


async def test_webhook_requires_its_service_token(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload: dict[str, Any] = {"version": "4", "status": "firing", "alerts": []}

    monkeypatch.delenv("ALERT_WEBHOOK_TOKEN", raising=False)
    unconfigured = await client.post(
        "/api/v1/alerts/webhook",
        json=payload,
        headers={"Authorization": f"Bearer {TEST_WEBHOOK_TOKEN}"},
    )
    assert unconfigured.status_code == 503

    monkeypatch.setenv("ALERT_WEBHOOK_TOKEN", TEST_WEBHOOK_TOKEN)
    wrong = await client.post(
        "/api/v1/alerts/webhook",
        json=payload,
        headers={"Authorization": "Bearer wrong-service-token"},
    )
    assert wrong.status_code == 401

    user_token = await client.post(
        "/api/v1/alerts/webhook",
        json=payload,
        headers={"Authorization": f"Bearer {TEST_ADMIN_TOKEN}"},
    )
    assert user_token.status_code == 401

    accepted = await client.post(
        "/api/v1/alerts/webhook",
        json=payload,
        headers={"Authorization": f"Bearer {TEST_WEBHOOK_TOKEN}"},
    )
    assert accepted.status_code == 200
    assert accepted.json() == {"processed": 0, "suppressed": 0}
