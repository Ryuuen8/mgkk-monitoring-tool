"""Load, validate, and resolve the YAML/JSON files in ``profiles/``."""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from app.profiles.registry import ProfileRegistry
from app.profiles.schema import (
    BASELINE_PROFILE,
    DEFAULT_THRESHOLDS,
    DeviceProfile,
    ProfileMatch,
    ResolvedProfile,
)

DEFAULT_PROFILES_DIR = Path(__file__).resolve().parents[3] / "profiles"
_PROFILE_SUFFIXES = {".yaml", ".yml", ".json"}


class ProfileError(RuntimeError):
    """A profile file is missing, invalid, or cannot be resolved."""


def configured_profiles_dir() -> Path:
    return Path(
        os.getenv("PROFILES_DIR", str(DEFAULT_PROFILES_DIR))
    ).expanduser()


def _load_mapping(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProfileError(f"{path.name}: cannot read file: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        detail = str(exc).replace("\n", " ")
        raise ProfileError(f"{path.name}: invalid YAML/JSON: {detail}") from exc
    if not isinstance(data, dict):
        raise ProfileError(f"{path.name}: top-level mapping is required")
    return data


def _format_validation_error(path: Path, exc: ValidationError) -> str:
    messages = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "<root>"
        messages.append(f"{path.name}: {location}: {error['msg']}")
    return "; ".join(messages)


def _merge_match(parent: ProfileMatch, child: ProfileMatch) -> ProfileMatch:
    return ProfileMatch(
        sys_object_id_prefix=(
            child.sys_object_id_prefix
            if child.sys_object_id_prefix is not None
            else parent.sys_object_id_prefix
        ),
        sys_descr_regex=(
            child.sys_descr_regex
            if child.sys_descr_regex is not None
            else parent.sys_descr_regex
        ),
        entity_model_regex=(
            child.entity_model_regex
            if child.entity_model_regex is not None
            else parent.entity_model_regex
        ),
    )


def _inherit[T](child: T | None, parent: T | None) -> T | None:
    return child if child is not None else parent


def _resolve(
    name: str,
    raw: Mapping[str, tuple[DeviceProfile, Path]],
    resolved: dict[str, ResolvedProfile],
    stack: tuple[str, ...],
) -> ResolvedProfile:
    if name in resolved:
        return resolved[name]
    if name in stack:
        chain = " -> ".join((*stack, name))
        source = raw[name][1].name
        raise ProfileError(f"{source}: inherits: cycle detected ({chain})")

    profile, path = raw[name]
    parent: ResolvedProfile | None = None
    if profile.inherits is not None:
        if profile.inherits not in raw:
            raise ProfileError(
                f"{path.name}: inherits: unknown profile "
                f"{profile.inherits!r}"
            )
        parent = _resolve(
            profile.inherits, raw, resolved, (*stack, name)
        )

    if parent is None:
        match = profile.match
        vendor = profile.vendor
        device_type = profile.device_type
        os_family = profile.os_family
        metrics = dict(profile.metrics)
        flags = dict(profile.flags)
        ssh = profile.ssh
        thresholds = {
            **DEFAULT_THRESHOLDS,
            **{
                key: float(value)
                for key, value in profile.thresholds.model_dump(
                    exclude_none=True
                ).items()
            },
        }
    else:
        match = _merge_match(parent.match, profile.match)
        vendor = _inherit(profile.vendor, parent.vendor)
        device_type = _inherit(profile.device_type, parent.device_type)
        os_family = _inherit(profile.os_family, parent.os_family)
        metrics = {**parent.metrics, **profile.metrics}
        flags = {**parent.flags, **profile.flags}
        ssh = (
            profile.ssh
            if profile.ssh.enabled or profile.ssh.commands
            else parent.ssh
        )
        thresholds = {
            **parent.thresholds,
            **{
                key: float(value)
                for key, value in profile.thresholds.model_dump(
                    exclude_none=True
                ).items()
            },
        }

    if name != BASELINE_PROFILE and not match.has_rules:
        raise ProfileError(
            f"{path.name}: match: a profile needs sysObjectID_prefix "
            "or sysDescr_regex (directly or from its parent)"
        )

    from app.collectors.registry import collector_names

    if profile.collector != "snmp" and profile.collector not in collector_names():
        raise ProfileError(
            f"{path.name}: collector: unknown collector {profile.collector!r}"
        )

    result = ResolvedProfile(
        name=name,
        source=path.name,
        inherits=profile.inherits,
        match=match,
        collector=profile.collector,
        vendor=vendor,
        device_type=device_type,
        os_family=os_family,
        metrics=metrics,
        thresholds=thresholds,
        flags=flags,
        ssh=ssh,
    )
    resolved[name] = result
    return result


def load_profile_files(directory: Path | None = None) -> ProfileRegistry:
    """Load every profile in ``directory`` or fail with a file+field error."""

    root = Path(directory) if directory is not None else configured_profiles_dir()
    if not root.is_dir():
        raise ProfileError(f"{root}: profiles directory not found")

    paths = sorted(
        path
        for path in root.iterdir()
        if path.is_file() and path.suffix.lower() in _PROFILE_SUFFIXES
    )
    if not paths:
        raise ProfileError(f"{root}: no profile files found")

    raw: dict[str, tuple[DeviceProfile, Path]] = {}
    for path in paths:
        data = _load_mapping(path)
        try:
            profile = DeviceProfile.model_validate(data)
        except ValidationError as exc:
            raise ProfileError(_format_validation_error(path, exc)) from None
        if profile.name in raw:
            other = raw[profile.name][1].name
            raise ProfileError(
                f"{path.name}: name: duplicate profile {profile.name!r} "
                f"(already defined in {other})"
            )
        raw[profile.name] = (profile, path)

    if BASELINE_PROFILE not in raw:
        raise ProfileError(
            f"{root}: baseline profile {BASELINE_PROFILE!r} is required"
        )

    resolved: dict[str, ResolvedProfile] = {}
    for name in raw:
        _resolve(name, raw, resolved, ())

    ordered = sorted(resolved.values(), key=lambda profile: profile.name)
    return ProfileRegistry(ordered)
