#!/usr/bin/env python3
"""Apply deployment settings and optional AD federation to the MGKK realm.

The realm itself is imported from realm-mgkk.json. This script updates the
browser client URLs, ensures the role groups exist, and, when enabled, creates
or updates the LDAP user federation and its group mapper. It is idempotent and
uses only the Python standard library so the one-shot container needs no extra
packages.
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any
from urllib import error, parse, request
from urllib.parse import urlparse

REALM = os.getenv("KEYCLOAK_REALM", "mgkk")
BASE_URL = os.getenv("KEYCLOAK_URL", "http://keycloak:8080").rstrip("/")
PUBLIC_URL = os.getenv("KEYCLOAK_PUBLIC_URL", "").rstrip("/")
REALM_ROLE_GROUPS = {
    "MGKK-Admins": "admin",
    "MGKK-Operators": "operator",
    "MGKK-Viewers": "viewer",
}
DEV_USERS = {
    "dev-admin": ("admin", "MGKK-Admins"),
    "dev-operator": ("operator", "MGKK-Operators"),
    "dev-viewer": ("viewer", "MGKK-Viewers"),
}
TIMEOUT_SECONDS = 30
LDAP_PROVIDER_TYPE = "org.keycloak.storage.UserStorageProvider"
LDAP_MAPPER_TYPE = "org.keycloak.storage.ldap.mappers.LDAPStorageMapper"


class ConfigurationError(RuntimeError):
    """A required setting is missing or invalid."""


class KeycloakError(RuntimeError):
    """Keycloak rejected an API request."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigurationError(f"{name} must be set")
    return value


def optional_env(name: str, default: str) -> str:
    value = os.getenv(name, "").strip()
    return value or default


def _request(
    method: str,
    path: str,
    *,
    token: str | None = None,
    payload: Any | None = None,
    form: dict[str, str] | None = None,
) -> Any | None:
    headers = {"Accept": "application/json"}
    data: bytes | None = None
    if form is not None:
        data = parse.urlencode(form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if PUBLIC_URL:
        parsed = urlparse(PUBLIC_URL)
        if parsed.netloc:
            headers["X-Forwarded-Proto"] = "https"
            headers["X-Forwarded-Host"] = parsed.netloc
            headers["X-Forwarded-Port"] = "443"

    req = request.Request(
        f"{BASE_URL}{path}", data=data, headers=headers, method=method
    )
    try:
        with request.urlopen(req, timeout=TIMEOUT_SECONDS) as response:
            body = response.read()
            if not body:
                return None
            return json.loads(body)
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace").strip()
        message = f"{method} {path} returned HTTP {exc.code}"
        if detail:
            message = f"{message}: {detail[:800]}"
        raise KeycloakError(message, exc.code) from None
    except error.URLError as exc:
        raise KeycloakError(f"{method} {path} failed: {exc.reason}") from None
    except json.JSONDecodeError as exc:
        raise KeycloakError(f"{method} {path} returned invalid JSON: {exc}") from None


def admin_token() -> str:
    username = required_env("KEYCLOAK_ADMIN_USERNAME")
    password = required_env("KEYCLOAK_ADMIN_PASSWORD")
    last_error: KeycloakError | None = None
    for attempt in range(20):
        try:
            result = _request(
                "POST",
                "/realms/master/protocol/openid-connect/token",
                form={
                    "client_id": "admin-cli",
                    "grant_type": "password",
                    "username": username,
                    "password": password,
                },
            )
            if not isinstance(result, dict) or "access_token" not in result:
                raise ConfigurationError("Keycloak token response has no access_token")
            return str(result["access_token"])
        except KeycloakError as exc:
            last_error = exc
            if exc.status is not None and exc.status < 500:
                break
            if attempt < 19:
                time.sleep(2)
    raise ConfigurationError(f"cannot obtain a Keycloak admin token: {last_error}")


def update_web_client(token: str) -> None:
    monitor_url = required_env("MONITOR_PUBLIC_URL").rstrip("/")
    origins = [monitor_url]
    redirects = [f"{monitor_url}/*"]
    dev_origin = os.getenv("KEYCLOAK_DEV_ORIGIN", "").strip().rstrip("/")
    if dev_origin:
        origins.append(dev_origin)
        redirects.append(f"{dev_origin}/*")

    clients = _request(
        "GET",
        f"/admin/realms/{REALM}/clients?clientId=mgkk-web",
        token=token,
    )
    if not isinstance(clients, list) or not clients:
        raise ConfigurationError("Keycloak client mgkk-web was not imported")
    client = clients[0]
    attributes = dict(client.get("attributes") or {})
    attributes["pkce.code.challenge.method"] = "S256"
    attributes["post.logout.redirect.uris"] = "##".join(redirects)
    updated = {
        **client,
        "redirectUris": redirects,
        "webOrigins": origins,
        "attributes": attributes,
    }
    _request(
        "PUT",
        f"/admin/realms/{REALM}/clients/{client['id']}",
        token=token,
        payload=updated,
    )
    print(f"Updated mgkk-web redirect URIs for {monitor_url}")


def find_group(token: str, name: str) -> dict[str, Any] | None:
    groups = _request(
        "GET",
        f"/admin/realms/{REALM}/groups?search={parse.quote(name)}&exact=true",
        token=token,
    )
    if not isinstance(groups, list):
        return None
    for group in groups:
        if group.get("name") == name and group.get("path") == f"/{name}":
            return group
    return None


def ensure_group(token: str, name: str) -> dict[str, Any]:
    group = find_group(token, name)
    if group is None:
        _request(
            "POST",
            f"/admin/realms/{REALM}/groups",
            token=token,
            payload={"name": name},
        )
        group = find_group(token, name)
    if group is None:
        raise ConfigurationError(f"cannot create Keycloak group {name}")
    return group


def ensure_group_role(
    token: str, group: dict[str, Any], role_name: str
) -> None:
    role = _request(
        "GET", f"/admin/realms/{REALM}/roles/{parse.quote(role_name)}", token=token
    )
    if not isinstance(role, dict):
        raise ConfigurationError(f"Keycloak realm role {role_name} is missing")
    mappings = _request(
        "GET",
        f"/admin/realms/{REALM}/groups/{group['id']}/role-mappings/realm",
        token=token,
    )
    if isinstance(mappings, list) and any(
        mapping.get("name") == role_name for mapping in mappings
    ):
        return
    _request(
        "POST",
        f"/admin/realms/{REALM}/groups/{group['id']}/role-mappings/realm",
        token=token,
        payload=[{"id": role["id"], "name": role["name"]}],
    )


def ensure_role_groups(token: str) -> None:
    for group_name, role_name in REALM_ROLE_GROUPS.items():
        group = ensure_group(token, group_name)
        ensure_group_role(token, group, role_name)
        print(f"Ensured group {group_name} -> {role_name}")


def _ldap_defaults(vendor: str) -> dict[str, str]:
    if vendor == "ad":
        return {
            "username_attribute": "sAMAccountName",
            "rdn_attribute": "cn",
            "uuid_attribute": "objectGUID",
            "user_object_classes": "person, organizationalPerson, user",
            "group_object_classes": "group",
        }
    if vendor == "other":
        return {
            "username_attribute": "uid",
            "rdn_attribute": "cn",
            "uuid_attribute": "entryUUID",
            "user_object_classes": "inetOrgPerson, organizationalPerson",
            "group_object_classes": "groupOfNames",
        }
    raise ConfigurationError("KEYCLOAK_AD_VENDOR must be 'ad' or 'other'")


def _component_by_name(
    token: str, provider_type: str, name: str
) -> dict[str, Any] | None:
    components = _request(
        "GET",
        f"/admin/realms/{REALM}/components?type={parse.quote(provider_type)}",
        token=token,
    )
    if not isinstance(components, list):
        return None
    for component in components:
        if component.get("name") == name:
            return component
    return None


def configure_ldap(token: str) -> str:
    connection_url = required_env("KEYCLOAK_AD_URL")
    bind_dn = required_env("KEYCLOAK_AD_BIND_DN")
    bind_credential = required_env("KEYCLOAK_AD_BIND_CREDENTIAL")
    users_dn = required_env("KEYCLOAK_AD_USERS_DN")
    groups_dn = required_env("KEYCLOAK_AD_GROUPS_DN")
    vendor = os.getenv("KEYCLOAK_AD_VENDOR", "ad").strip().lower()
    defaults = _ldap_defaults(vendor)

    realm = _request("GET", f"/admin/realms/{REALM}", token=token)
    if not isinstance(realm, dict) or "id" not in realm:
        raise ConfigurationError("cannot read the Keycloak realm representation")

    component_name = "MGKK AD" if vendor == "ad" else "MGKK LDAP"
    config = {
        "enabled": ["true"],
        "priority": ["0"],
        "vendor": [vendor],
        "connectionUrl": [connection_url],
        "useStartTls": [str(env_bool("KEYCLOAK_AD_USE_STARTTLS")).lower()],
        "connectionTimeout": ["5000"],
        "readTimeout": ["60000"],
        "bindDn": [bind_dn],
        "bindCredential": [bind_credential],
        "usersDn": [users_dn],
        "usernameLDAPAttribute": [
            optional_env(
                "KEYCLOAK_AD_USERNAME_ATTRIBUTE", defaults["username_attribute"]
            )
        ],
        "rdnLDAPAttribute": [
            optional_env("KEYCLOAK_AD_RDN_ATTRIBUTE", defaults["rdn_attribute"])
        ],
        "uuidLDAPAttribute": [
            optional_env("KEYCLOAK_AD_UUID_ATTRIBUTE", defaults["uuid_attribute"])
        ],
        "userObjectClasses": [
            optional_env(
                "KEYCLOAK_AD_USER_OBJECT_CLASSES", defaults["user_object_classes"]
            )
        ],
        "groupObjectClasses": [
            optional_env(
                "KEYCLOAK_AD_GROUP_OBJECT_CLASSES",
                defaults["group_object_classes"],
            )
        ],
        "searchScope": ["2"],
        "editMode": ["READ_ONLY"],
        "importEnabled": ["true"],
        "syncRegistrations": ["false"],
        "validatePasswordPolicy": ["false"],
        "trustEmail": ["true"],
        "useTruststoreSpi": ["ldapsOnly"],
        "connectionPooling": ["true"],
        "pagination": ["true"],
        "batchSizeForSync": ["1000"],
        "allowKerberosAuthentication": ["false"],
        "debug": ["false"],
        "useKerberosForPasswordAuthentication": ["false"],
    }
    existing = _component_by_name(token, LDAP_PROVIDER_TYPE, component_name)
    if existing is None:
        _request(
            "POST",
            f"/admin/realms/{REALM}/components",
            token=token,
            payload={
                "name": component_name,
                "providerId": "ldap",
                "providerType": LDAP_PROVIDER_TYPE,
                "parentId": realm["id"],
                "config": config,
            },
        )
        existing = _component_by_name(token, LDAP_PROVIDER_TYPE, component_name)
    else:
        _request(
            "PUT",
            f"/admin/realms/{REALM}/components/{existing['id']}",
            token=token,
            payload={
                **existing,
                "config": {**existing.get("config", {}), **config},
            },
        )
    if existing is None:
        raise ConfigurationError(f"cannot create Keycloak component {component_name}")
    print(f"Configured {component_name} federation for {connection_url}")

    mapper_name = f"{component_name} groups"
    mapper_config = {
        "groups.dn": [groups_dn],
        "group.name.ldap.attribute": ["cn"],
        "group.object.classes": [config["groupObjectClasses"][0]],
        "preserve.group.inheritance": ["true"],
        "membership.ldap.attribute": ["member"],
        "membership.attribute.type": ["DN"],
        "membership.user.ldap.attribute": ["cn"],
        "groups.path": ["/"],
        "mode": ["READ_ONLY"],
        "user.roles": ["false"],
        "group.membership.attribute": ["member"],
        "drop.non.existing.groups.during.sync": ["false"],
    }
    mapper = _component_by_name(token, LDAP_MAPPER_TYPE, mapper_name)
    if mapper is None:
        _request(
            "POST",
            f"/admin/realms/{REALM}/components",
            token=token,
            payload={
                "name": mapper_name,
                "providerId": "group-ldap-mapper",
                "providerType": LDAP_MAPPER_TYPE,
                "parentId": existing["id"],
                "config": mapper_config,
            },
        )
    else:
        _request(
            "PUT",
            f"/admin/realms/{REALM}/components/{mapper['id']}",
            token=token,
            payload={
                **mapper,
                "config": {**mapper.get("config", {}), **mapper_config},
            },
        )
    print(f"Configured LDAP group mapper {mapper_name}")

    if env_bool("KEYCLOAK_AD_SYNC_ON_START", True):
        _request(
            "POST",
            f"/admin/realms/{REALM}/user-storage/"
            f"{existing['id']}/sync?action=triggerFullSync",
            token=token,
        )
        print("Triggered an initial AD/LDAP full sync")
    return str(existing["id"])


def ensure_dev_users(token: str) -> None:
    password = required_env("KEYCLOAK_DEV_PASSWORD")
    for username, (role_name, group_name) in DEV_USERS.items():
        users = _request(
            "GET",
            f"/admin/realms/{REALM}/users?username={parse.quote(username)}&exact=true",
            token=token,
        )
        user = users[0] if isinstance(users, list) and users else None
        if user is None:
            _request(
                "POST",
                f"/admin/realms/{REALM}/users",
                token=token,
                payload={
                    "username": username,
                    "email": f"{username}@example.invalid",
                    "firstName": "Dev",
                    "lastName": role_name.title(),
                    "enabled": True,
                    "emailVerified": True,
                },
            )
            users = _request(
                "GET",
                f"/admin/realms/{REALM}/users?username={parse.quote(username)}"
                "&exact=true",
                token=token,
            )
            user = users[0] if isinstance(users, list) and users else None
        if user is None:
            raise ConfigurationError(f"cannot create dev user {username}")
        _request(
            "PUT",
            f"/admin/realms/{REALM}/users/{user['id']}/reset-password",
            token=token,
            payload={"type": "password", "value": password, "temporary": False},
        )
        group = ensure_group(token, group_name)
        memberships = _request(
            "GET",
            f"/admin/realms/{REALM}/users/{user['id']}/groups",
            token=token,
        )
        if not isinstance(memberships, list) or not any(
            item.get("id") == group["id"] for item in memberships
        ):
            _request(
                "PUT",
                f"/admin/realms/{REALM}/users/{user['id']}/groups/{group['id']}",
                token=token,
            )
        print(f"Ensured dev user {username} -> {role_name}")


def main() -> None:
    token = admin_token()
    update_web_client(token)
    ensure_role_groups(token)
    if env_bool("KEYCLOAK_AD_FEDERATION_ENABLED"):
        configure_ldap(token)
    else:
        print("AD/LDAP federation is disabled")
    if env_bool("KEYCLOAK_DEV_USERS"):
        ensure_dev_users(token)
    print("Keycloak realm configuration complete")


if __name__ == "__main__":
    try:
        main()
    except (ConfigurationError, KeycloakError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
