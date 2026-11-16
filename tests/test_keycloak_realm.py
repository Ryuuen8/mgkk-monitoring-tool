from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
REALM_PATH = ROOT / "deploy" / "keycloak" / "realm-mgkk.json"
CONFIG_SCRIPT = ROOT / "deploy" / "keycloak" / "configure_keycloak.py"
COMPOSE_PATH = ROOT / "compose.yaml"


def _realm() -> dict[str, Any]:
    data = json.loads(REALM_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _walk_keys(value: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            keys.add(str(key))
            keys.update(_walk_keys(child))
    elif isinstance(value, list):
        for child in value:
            keys.update(_walk_keys(child))
    return keys


def test_realm_has_expected_roles_and_no_local_users() -> None:
    realm = _realm()
    assert realm["realm"] == "mgkk"
    assert realm["enabled"] is True
    roles = {role["name"] for role in realm["roles"]["realm"]}
    assert roles == {"admin", "operator", "viewer"}
    assert not realm.get("users")


def test_groups_map_to_realm_roles() -> None:
    groups = {group["name"]: group for group in _realm()["groups"]}
    assert groups["MGKK-Admins"]["realmRoles"] == ["admin"]
    assert groups["MGKK-Operators"]["realmRoles"] == ["operator"]
    assert groups["MGKK-Viewers"]["realmRoles"] == ["viewer"]


def test_browser_client_uses_pkce_and_api_audience() -> None:
    clients = {client["clientId"]: client for client in _realm()["clients"]}
    web = clients["mgkk-web"]
    assert web["publicClient"] is True
    assert web["standardFlowEnabled"] is True
    assert web["directAccessGrantsEnabled"] is False
    assert web["attributes"]["pkce.code.challenge.method"] == "S256"
    assert clients["mgkk-api"]["bearerOnly"] is True

    mappers = {mapper["name"]: mapper for mapper in web["protocolMappers"]}
    audience = mappers["mgkk-api-audience"]
    assert audience["protocolMapper"] == "oidc-audience-mapper"
    assert audience["config"]["included.client.audience"] == "mgkk-api"


def test_realm_export_contains_no_secret_fields() -> None:
    keys = _walk_keys(_realm())
    assert "secret" not in keys
    assert "bindCredential" not in keys
    assert "credentials" not in keys
    assert "password" not in keys


def test_configure_script_is_valid_python() -> None:
    source = CONFIG_SCRIPT.read_text(encoding="utf-8")
    compile(source, str(CONFIG_SCRIPT), "exec")


def test_keycloak_services_do_not_publish_ports() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    services = compose["services"]
    assert services["keycloak"]["image"] == "quay.io/keycloak/keycloak:26.4.0"
    assert "ports" not in services["keycloak"]
    assert "ports" not in services["keycloak-config"]
    assert "ports" not in services["keycloak-db-init"]
    environment = services["keycloak"]["environment"]
    assert ":?" in environment["KC_BOOTSTRAP_ADMIN_PASSWORD"]
