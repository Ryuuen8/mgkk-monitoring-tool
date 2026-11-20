"""Match a device's SNMP identity against the loaded profiles."""

import logging
import os
import re
from dataclasses import dataclass

from app.collectors.generic_snmp import probe_identity
from app.models.credentials import CredentialProfile
from app.profiles import BASELINE_PROFILE, ProfileRegistry, get_registry
from app.profiles.schema import normalize_oid

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DetectionResult:
    profile: str
    basic_metrics_only: bool
    matched: bool
    vendor: str | None = None
    device_type: str | None = None
    os_family: str | None = None


def detection_timeout() -> float:
    try:
        value = float(os.getenv("PROFILE_DETECTION_TIMEOUT_SECONDS", "2"))
    except ValueError:
        return 2.0
    return max(0.1, value)


def _prefix_matches(object_id: str, prefix: str) -> bool:
    return object_id == prefix or object_id.startswith(f"{prefix}.")


def match_profile(
    registry: ProfileRegistry,
    sys_object_id: str | None,
    sys_descr: str | None,
    entity_model: str | None = None,
) -> DetectionResult:
    """Pick the most specific matching profile, falling back to the baseline."""
    try:
        object_id = normalize_oid(sys_object_id) if sys_object_id else None
    except ValueError:
        object_id = None
    candidates: list[tuple[int, int, str]] = []
    for candidate_profile in registry.candidates():
        prefix = candidate_profile.match.sys_object_id_prefix
        description_pattern = candidate_profile.match.sys_descr_regex
        entity_pattern = candidate_profile.match.entity_model_regex
        if prefix is not None and (
            object_id is None or not _prefix_matches(object_id, prefix)
        ):
            continue
        if description_pattern is not None and (
            not sys_descr or re.search(description_pattern, sys_descr) is None
        ):
            continue
        if entity_pattern is not None and (
            not entity_model or re.search(entity_pattern, entity_model) is None
        ):
            continue
        prefix_score = len(prefix.split(".")) if prefix is not None else 0
        regex_score = sum(
            1
            for value in (description_pattern, entity_pattern)
            if value is not None
        )
        candidates.append(
            (prefix_score, regex_score, candidate_profile.name)
        )

    if not candidates:
        return DetectionResult(
            profile=BASELINE_PROFILE,
            basic_metrics_only=True,
            matched=False,
        )

    _, _, name = min(
        candidates, key=lambda item: (-item[0], -item[1], item[2])
    )
    profile = registry.get(name)
    return DetectionResult(
        profile=name,
        basic_metrics_only=name == BASELINE_PROFILE,
        matched=True,
        vendor=profile.vendor if profile is not None else None,
        device_type=profile.device_type if profile is not None else None,
        os_family=profile.os_family if profile is not None else None,
    )

async def detect_device_profile(
    address: str,
    credential: CredentialProfile,
    registry: ProfileRegistry | None = None,
    *,
    entity_model: str | None = None,
) -> DetectionResult:
    """Read the identity and match it; any probe failure means baseline."""
    active_registry = registry or get_registry()
    try:
        object_id, description = await probe_identity(
            address, credential, timeout=detection_timeout()
        )
    except Exception as exc:  # noqa: BLE001 - detection must never fail a create
        logger.warning(
            "Profile detection failed for %s: %s", address, type(exc).__name__
        )
        return DetectionResult(
            profile=BASELINE_PROFILE,
            basic_metrics_only=True,
            matched=False,
        )
    return match_profile(
        active_registry, object_id, description, entity_model
    )
