"""Admin-managed profile files: validate the whole set before writing."""

import os
import re
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from app.profiles import load_profile_files
from app.profiles.loader import ProfileError, configured_profiles_dir

PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*\.(yaml|yml|json)$")
_SUFFIXES = {".yaml", ".yml", ".json"}
_SECRET_MARKERS = (
    "secret",
    "password",
    "passphrase",
    "community",
    "token",
    "credential",
    "private_key",
    "auth_key",
    "privacy_key",
)


class ProfileFileError(RuntimeError):
    """A profile file name or request is not acceptable."""


def _path(name: str) -> Path:
    if not PROFILE_NAME_RE.fullmatch(name):
        raise ProfileFileError(
            "profile file name must match [a-z0-9][a-z0-9._-]*.yaml|yml|json"
        )
    return configured_profiles_dir() / name


def _reject_secret_keys(value: Any, location: str = "") -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if any(marker in lowered for marker in _SECRET_MARKERS):
                where = f"{location}.{key_text}" if location else key_text
                raise ProfileFileError(
                    f"{where}: profiles must not contain secrets or credentials"
                )
            _reject_secret_keys(child, f"{location}.{key_text}" if location else key_text)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_secret_keys(child, f"{location}[{index}]")


def _validate_text(name: str, text: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        detail = str(exc).replace("\n", " ")
        raise ProfileError(f"{name}: invalid YAML/JSON: {detail}") from exc
    if not isinstance(data, dict):
        raise ProfileError(f"{name}: top-level mapping is required")
    _reject_secret_keys(data)
    return data


def _validate_with_existing(name: str, text: str | None) -> None:
    """Validate the candidate file against every other file in the directory."""
    root = configured_profiles_dir()
    if not root.is_dir():
        raise ProfileFileError(f"{root}: profiles directory not found")
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)
        for path in root.iterdir():
            if (
                path.is_file()
                and path.name != name
                and path.suffix.lower() in _SUFFIXES
            ):
                (staging / path.name).write_text(
                    path.read_text(encoding="utf-8"), encoding="utf-8"
                )
        if text is not None:
            (staging / name).write_text(text, encoding="utf-8")
        load_profile_files(staging)


def list_profile_files() -> list[dict[str, Any]]:
    root = configured_profiles_dir()
    if not root.is_dir():
        raise ProfileFileError(f"{root}: profiles directory not found")
    entries = []
    for path in sorted(root.iterdir()):
        if path.is_file() and path.suffix.lower() in _SUFFIXES:
            stat = path.stat()
            entries.append(
                {
                    "name": path.name,
                    "size_bytes": stat.st_size,
                    "updated_at": datetime.fromtimestamp(stat.st_mtime, UTC),
                }
            )
    return entries


def read_profile_file(name: str) -> str:
    path = _path(name)
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ProfileFileError(f"{name}: profile file not found") from exc
    except OSError as exc:
        raise ProfileFileError(f"{name}: cannot read file: {exc}") from exc


def save_profile_file(name: str, text: str) -> None:
    _path(name)
    _validate_text(name, text)
    _validate_with_existing(name, text)
    path = configured_profiles_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def delete_profile_file(name: str) -> None:
    path = _path(name)
    if not path.is_file():
        raise ProfileFileError(f"{name}: profile file not found")
    _validate_with_existing(name, None)
    path.unlink()
