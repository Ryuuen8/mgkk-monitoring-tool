"""Profile format, loader, matching, and startup failure tests."""

from pathlib import Path

import pytest
from app import worker
from app.main import app, lifespan
from app.profiles import (
    BASELINE_PROFILE,
    DEFAULT_THRESHOLDS,
    ProfileError,
    load_profile_files,
    reset_profile_registry,
)
from app.profiles.detection import match_profile

BASELINE = """
schema_version: 1
name: generic-snmp
match: {}
metrics:
  uptime:
    mib: SNMPv2-MIB
    object: sysUpTime
    unit: seconds
    label: uptime_seconds
flags:
  if64: true
"""


@pytest.fixture(autouse=True)
def _clean_registry():
    reset_profile_registry()
    yield
    reset_profile_registry()


def write_profile(root: Path, filename: str, content: str) -> None:
    (root / filename).write_text(content, encoding="utf-8")


def test_loader_resolves_inheritance_and_overrides(tmp_path: Path) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "lab-router.yaml",
        """
schema_version: 1
name: lab-router
inherits: generic-snmp
match:
  sysObjectID_prefix: 1.3.6.1.4.1.4242
metrics:
  uptime:
    mib: SNMPv2-MIB
    object: sysUpTime
    unit: seconds
    label: router_uptime_seconds
    scale: 2
  cpu:
    mib: LAB-MIB
    object: labCpu
    unit: percent
    label: cpu_usage_percent
flags:
  vendor_quirk: true
thresholds:
  temperature_celsius: 62
  utilization_ratio: 0.9
""",
    )

    registry = load_profile_files(tmp_path)
    profile = registry.get("lab-router")

    assert profile is not None
    assert profile.inherits == "generic-snmp"
    assert profile.metrics["uptime"].label == "router_uptime_seconds"
    assert profile.metrics["uptime"].scale == 2
    assert profile.metrics["cpu"].unit == "percent"
    assert profile.flags == {"if64": True, "vendor_quirk": True}
    assert profile.thresholds["temperature_celsius"] == 62
    assert profile.thresholds["utilization_ratio"] == 0.9
    assert profile.thresholds["latency_ms"] == DEFAULT_THRESHOLDS["latency_ms"]
    assert profile.match.sys_object_id_prefix == "1.3.6.1.4.1.4242"
    assert registry.baseline.name == BASELINE_PROFILE


def test_loader_reports_file_and_field_for_unknown_key(tmp_path: Path) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "broken.yaml",
        """
schema_version: 1
name: broken
match:
  sysObjectID_prefix: 1.3.6.1.4.1.9999
metrics:
  traffic:
    mib: IF-MIB
    object: ifHCInOctets
    unit: bytes
    label: interface_in_bytes_total
    scael: 2
""",
    )

    with pytest.raises(ProfileError) as caught:
        load_profile_files(tmp_path)
    message = str(caught.value)
    assert "broken.yaml" in message
    assert "metrics.traffic.scael" in message


def test_loader_reports_invalid_regex(tmp_path: Path) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "bad-regex.yaml",
        """
schema_version: 1
name: bad-regex
match:
  sysDescr_regex: "["
""",
    )

    with pytest.raises(ProfileError) as caught:
        load_profile_files(tmp_path)
    message = str(caught.value)
    assert "bad-regex.yaml" in message
    assert "match.sysDescr_regex" in message


def test_loader_rejects_inheritance_cycles(tmp_path: Path) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "a.yaml",
        """
schema_version: 1
name: a
inherits: b
match:
  sysObjectID_prefix: 1.3.6.1.4.1.1
""",
    )
    write_profile(
        tmp_path,
        "b.yaml",
        """
schema_version: 1
name: b
inherits: a
match:
  sysObjectID_prefix: 1.3.6.1.4.1.2
""",
    )

    with pytest.raises(ProfileError, match="cycle detected.*a -> b -> a"):
        load_profile_files(tmp_path)


def test_loader_rejects_missing_parent_and_baseline(tmp_path: Path) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "orphan.yaml",
        """
schema_version: 1
name: orphan
inherits: missing
match:
  sysObjectID_prefix: 1.3.6.1.4.1.3
""",
    )
    with pytest.raises(ProfileError, match="unknown profile 'missing'"):
        load_profile_files(tmp_path)

    empty = tmp_path / "empty"
    empty.mkdir()
    write_profile(
        empty,
        "only-vendor.yaml",
        """
schema_version: 1
name: only-vendor
match:
  sysObjectID_prefix: 1.3.6.1.4.1.3
""",
    )
    with pytest.raises(ProfileError, match="baseline profile"):
        load_profile_files(empty)


def test_loader_rejects_duplicate_names(tmp_path: Path) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "another.yaml",
        """
schema_version: 1
name: generic-snmp
match: {}
""",
    )
    with pytest.raises(ProfileError, match="duplicate profile"):
        load_profile_files(tmp_path)


def test_loader_rejects_invalid_thresholds(tmp_path: Path) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "bad-thresholds.yaml",
        """
schema_version: 1
name: bad-thresholds
match:
  sysObjectID_prefix: 1.3.6.1.4.1.7000
thresholds:
  utilization_ratio: 1.5
  temperatre_celsius: 60
""",
    )

    with pytest.raises(ProfileError) as caught:
        load_profile_files(tmp_path)
    message = str(caught.value)
    assert "bad-thresholds.yaml" in message
    assert "thresholds.utilization_ratio" in message


def test_matching_prefers_specific_prefix_and_checks_descr(
    tmp_path: Path,
) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "vendor.yaml",
        """
schema_version: 1
name: vendor
match:
  sysObjectID_prefix: 1.3.6.1.4.1.9
""",
    )
    write_profile(
        tmp_path,
        "vendor-iosxe.yaml",
        """
schema_version: 1
name: vendor-iosxe
inherits: vendor
match:
  sysObjectID_prefix: 1.3.6.1.4.1.9.1
  sysDescr_regex: "(?i)Cisco IOS XE"
""",
    )
    write_profile(
        tmp_path,
        "descr-only.yaml",
        """
schema_version: 1
name: descr-only
match:
  sysDescr_regex: "LabOS"
""",
    )
    registry = load_profile_files(tmp_path)

    specific = match_profile(
        registry, "1.3.6.1.4.1.9.1.2494", "Cisco IOS XE Software"
    )
    assert specific.profile == "vendor-iosxe"
    assert specific.basic_metrics_only is False

    shorter = match_profile(
        registry, "1.3.6.1.4.1.9.7.1", "Cisco NX-OS Software"
    )
    assert shorter.profile == "vendor"

    regex_only = match_profile(registry, "1.3.6.1.4.1.5555", "LabOS 2.0")
    assert regex_only.profile == "descr-only"

    boundary = match_profile(registry, "1.3.6.1.4.1.99.1", "unknown")
    assert boundary.profile == BASELINE_PROFILE
    assert boundary.basic_metrics_only is True
    assert boundary.matched is False


def test_loader_inherits_identity_and_matches_entity_model(
    tmp_path: Path,
) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "lab-switch.yaml",
        """
schema_version: 1
name: lab-switch
inherits: generic-snmp
vendor: LabVendor
device_type: switch
os_family: other
flags:
  switching: true
match:
  sysObjectID_prefix: 1.3.6.1.4.1.4242
  entityModel_regex: "LabSwitch 9"
""",
    )
    write_profile(
        tmp_path,
        "lab-switch-specific.yaml",
        """
schema_version: 1
name: lab-switch-specific
inherits: lab-switch
device_type: other
match:
  sysObjectID_prefix: 1.3.6.1.4.1.4242.9
""",
    )
    registry = load_profile_files(tmp_path)

    inherited = registry.get("lab-switch")
    assert inherited is not None
    assert inherited.vendor == "LabVendor"
    assert inherited.device_type == "switch"
    assert inherited.switching is True
    assert inherited.routing is False

    matched = match_profile(
        registry,
        "1.3.6.1.4.1.4242.9.1",
        "unknown",
        entity_model="LabSwitch 9000 chassis",
    )
    assert matched.profile == "lab-switch-specific"
    assert matched.vendor == "LabVendor"
    assert matched.device_type == "other"
    assert matched.os_family == "other"

    no_entity = match_profile(
        registry,
        "1.3.6.1.4.1.4242.9.1",
        "unknown",
    )
    assert no_entity.profile == BASELINE_PROFILE
    assert no_entity.matched is False


async def test_api_lifespan_fails_on_broken_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_profile(
        tmp_path,
        "bad.yaml",
        """
schema_version: 1
name: bad
match: {}
metrics:
  broken:
    mib: IF-MIB
    object: ifHCInOctets
    unit: bytes
    label: interface_in_bytes_total
    nope: true
""",
    )
    monkeypatch.setenv("PROFILES_DIR", str(tmp_path))

    with pytest.raises(ProfileError, match="bad.yaml.*metrics.broken.nope"):
        async with lifespan(app):
            pass


def test_loader_rejects_an_unregistered_collector(tmp_path: Path) -> None:
    write_profile(tmp_path, "generic-snmp.yaml", BASELINE)
    write_profile(
        tmp_path,
        "plugin.yaml",
        """
schema_version: 1
name: plugin-profile
inherits: generic-snmp
collector: missing-plugin
match:
  sysDescr_regex: PluginOS
""",
    )

    with pytest.raises(ProfileError, match="collector: unknown collector 'missing-plugin'"):
        load_profile_files(tmp_path)


def test_worker_exits_on_broken_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail() -> None:
        raise ProfileError("bad.yaml: match: broken")

    monkeypatch.setattr(worker, "load_profiles", fail)

    with pytest.raises(SystemExit, match="profile configuration error: bad.yaml"):
        worker.main()
