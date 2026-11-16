"""Admin profile-file API validates the whole set before writing."""

import shutil
from pathlib import Path

import pytest
from app.profiles import (
    DEFAULT_PROFILES_DIR,
    get_registry,
    load_profiles,
    reset_profile_registry,
)
from conftest import TEST_VIEWER_TOKEN
from httpx import AsyncClient

VIEWER_AUTH = {"Authorization": f"Bearer {TEST_VIEWER_TOKEN}"}


@pytest.fixture
def profiles_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for path in DEFAULT_PROFILES_DIR.iterdir():
        if path.is_file():
            shutil.copyfile(path, tmp_path / path.name)
    monkeypatch.setenv("PROFILES_DIR", str(tmp_path))
    reset_profile_registry()
    load_profiles()
    try:
        yield tmp_path
    finally:
        reset_profile_registry()


NEW_PROFILE = """schema_version: 1
name: lab-switch
collector: snmp
inherits: generic-snmp
match:
  sysObjectID_prefix: 1.3.6.1.4.1.99999
"""


async def test_list_and_read_profile_files(
    client: AsyncClient, profiles_workspace: Path
) -> None:
    listed = await client.get("/api/v1/profiles/files")
    assert listed.status_code == 200
    names = {entry["name"] for entry in listed.json()}
    assert "generic-snmp.yaml" in names

    content = await client.get("/api/v1/profiles/files/generic-snmp.yaml")
    assert content.status_code == 200
    body = content.json()
    assert body["name"] == "generic-snmp.yaml"
    assert "name: generic-snmp" in body["content"]


async def test_profile_files_are_admin_only(client: AsyncClient) -> None:
    response = await client.get("/api/v1/profiles/files", headers=VIEWER_AUTH)

    assert response.status_code == 403


async def test_save_valid_profile_reloads_registry(
    client: AsyncClient, profiles_workspace: Path
) -> None:
    response = await client.put(
        "/api/v1/profiles/files/lab-switch.yaml",
        json={"content": NEW_PROFILE},
    )

    assert response.status_code == 200
    assert response.json()["name"] == "lab-switch.yaml"
    assert (profiles_workspace / "lab-switch.yaml").is_file()
    assert get_registry().get("lab-switch") is not None

    audit = await client.get("/api/v1/audit-log", params={"target_type": "profile_file"})
    assert audit.json()["items"][0]["action"] == "profile_file.create"


async def test_invalid_profile_is_rejected_and_not_written(
    client: AsyncClient, profiles_workspace: Path
) -> None:
    response = await client.put(
        "/api/v1/profiles/files/broken.yaml",
        json={"content": "name: broken\ninherits: [not-a-string]\n"},
    )

    assert response.status_code == 422
    assert not (profiles_workspace / "broken.yaml").exists()


async def test_duplicate_profile_name_is_rejected(
    client: AsyncClient, profiles_workspace: Path
) -> None:
    response = await client.put(
        "/api/v1/profiles/files/duplicate.yaml",
        json={"content": NEW_PROFILE.replace("lab-switch", "cisco-ios")},
    )

    assert response.status_code == 422
    assert "duplicate profile" in response.json()["detail"]


async def test_profile_secrets_are_rejected(
    client: AsyncClient, profiles_workspace: Path
) -> None:
    response = await client.put(
        "/api/v1/profiles/files/leaky.yaml",
        json={"content": "name: leaky\npassword: hunter2\n"},
    )

    assert response.status_code == 400
    assert "must not contain secrets" in response.json()["detail"]


async def test_baseline_profile_cannot_be_deleted(
    client: AsyncClient, profiles_workspace: Path
) -> None:
    response = await client.delete("/api/v1/profiles/files/generic-snmp.yaml")

    assert response.status_code == 422
    assert (profiles_workspace / "generic-snmp.yaml").is_file()


async def test_delete_profile_file(
    client: AsyncClient, profiles_workspace: Path
) -> None:
    (profiles_workspace / "lab-switch.yaml").write_text(NEW_PROFILE, encoding="utf-8")
    load_profiles()

    response = await client.delete("/api/v1/profiles/files/lab-switch.yaml")

    assert response.status_code == 204
    assert not (profiles_workspace / "lab-switch.yaml").exists()
    assert get_registry().get("lab-switch") is None

    audit = await client.get("/api/v1/audit-log", params={"action": "profile_file.delete"})
    assert audit.json()["items"][0]["actor_username"] == "admin"


async def test_invalid_file_name_is_rejected(client: AsyncClient) -> None:
    response = await client.get("/api/v1/profiles/files/Evil.yaml")

    assert response.status_code == 400


async def test_profile_signature_changes_with_files(
    profiles_workspace: Path,
) -> None:
    from app.profiles import profile_signature

    before = profile_signature()
    (profiles_workspace / "lab-switch.yaml").write_text(NEW_PROFILE, encoding="utf-8")

    assert profile_signature() != before
