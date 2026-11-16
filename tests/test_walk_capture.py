"""Unit tests for walk catalog parsing, value encoding and rendering."""

import argparse
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.lab.walks import (
    LabConfigError,
    WalkCatalogError,
    WalkRecord,
    encode_value,
    load_catalog,
    load_devices,
    render_walk,
    walk_filename,
)
from pysnmp.proto import rfc1902
from scripts.capture_snmp_walk import build_targets

CATALOG = Path(__file__).parents[1] / "deploy" / "lab" / "walks" / "cisco-iosxe.json"
DEVICES = (
    Path(__file__).parents[1] / "deploy" / "lab" / "walks" / "devices.example.json"
)


def test_loads_cisco_catalog() -> None:
    catalog = load_catalog(CATALOG)

    assert catalog.platform == "cisco-iosxe"
    names = [group.name for group in catalog.groups]
    assert names[0] == "system"
    assert "interfaces" in names
    assert "cisco-process" in names
    assert len(set(names)) == len(names)


def test_catalog_rejects_bad_oid(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(
        '{"platform": "test", "oids": [{"name": "system", "oid": "system"}]}',
        encoding="utf-8",
    )

    with pytest.raises(WalkCatalogError, match="dotted numeric OID"):
        load_catalog(path)


def test_catalog_rejects_duplicate_group(tmp_path: Path) -> None:
    path = tmp_path / "dupe.json"
    path.write_text(
        '{"platform": "test", "oids": ['
        '{"name": "system", "oid": "1.3.6.1.2.1.1"},'
        '{"name": "system", "oid": "1.3.6.1.2.1.2"}'
        "]}",
        encoding="utf-8",
    )

    with pytest.raises(WalkCatalogError, match="duplicated"):
        load_catalog(path)


def test_catalog_rejects_empty_oid_list(tmp_path: Path) -> None:
    path = tmp_path / "empty.json"
    path.write_text('{"platform": "test", "oids": []}', encoding="utf-8")

    with pytest.raises(WalkCatalogError, match="non-empty"):
        load_catalog(path)


def test_encodes_printable_octet_string_plain() -> None:
    assert encode_value(rfc1902.OctetString("Cisco IOS XE")) == (
        "4",
        "Cisco IOS XE",
    )


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("lab|owner", "6c61627c6f776e6572"),
        ("back\\slash", "6261636b5c736c617368"),
        (" padded ", "2070616464656420"),
    ],
)
def test_encodes_unsafe_octet_strings_as_hex(
    raw: str, expected: str
) -> None:
    assert encode_value(rfc1902.OctetString(raw)) == ("4x", expected)


def test_encodes_empty_octet_string() -> None:
    assert encode_value(rfc1902.OctetString("")) == ("4", "")


def test_encodes_numeric_application_types() -> None:
    assert encode_value(rfc1902.Counter32(5)) == ("65", "5")
    assert encode_value(rfc1902.Gauge32(7)) == ("66", "7")
    assert encode_value(rfc1902.TimeTicks(100)) == ("67", "100")
    assert encode_value(rfc1902.Counter64(2**63)) == ("70", str(2**63))
    assert encode_value(rfc1902.IpAddress("10.0.0.1")) == ("64", "10.0.0.1")


def test_encodes_universal_types() -> None:
    assert encode_value(rfc1902.Integer(-5)) == ("2", "-5")
    assert encode_value(rfc1902.ObjectIdentifier("1.3.6.1.2.1.1")) == (
        "6",
        "1.3.6.1.2.1.1",
    )


def test_render_sorts_deduplicates_and_keeps_headers_clean() -> None:
    captured = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
    text = render_walk(
        [
            WalkRecord("1.3.6.1.2.1.1.10.0", "65", "10"),
            WalkRecord("1.3.6.1.2.1.1.2.0", "6", "1.3.6.1.4.1.9.1.2494"),
            WalkRecord("1.3.6.1.2.1.1.10.0", "65", "11"),
        ],
        platform="cisco-iosxe",
        catalog_name="cisco-iosxe",
        captured_at=captured,
    )

    lines = text.splitlines()
    assert lines[1] == "# platform: cisco-iosxe"
    assert lines[3] == "# captured: 2026-11-15T12:00:00+00:00"
    assert lines[-2:] == [
        "1.3.6.1.2.1.1.2.0|6|1.3.6.1.4.1.9.1.2494",
        "1.3.6.1.2.1.1.10.0|65|11",
    ]
    assert "community" not in text.lower()
    assert "password" not in text.lower()


def test_render_rejects_empty_walk() -> None:
    with pytest.raises(ValueError, match="empty walk"):
        render_walk([], platform="cisco-iosxe", catalog_name="cisco-iosxe")


def test_walk_filename_separates_contexts() -> None:
    assert walk_filename("cisco-iosxe") == "cisco-iosxe.snmprec"
    assert (
        walk_filename("cisco-iosxe", "vlan-10")
        == "cisco-iosxe--vlan-10.snmprec"
    )
    assert (
        walk_filename("cisco-iosxe", "VLAN 10")
        == "cisco-iosxe--vlan-10.snmprec"
    )


def test_render_includes_device_label_only() -> None:
    text = render_walk(
        [WalkRecord("1.3.6.1.2.1.1.1.0", "4", "lab")],
        platform="cisco-iosxe",
        catalog_name="cisco-iosxe",
        device="cisco-iosxe-c9300",
    )

    assert "# device: cisco-iosxe-c9300" in text
    assert "# platform: cisco-iosxe" in text
    assert "192.0.2" not in text


def test_loads_example_device_list() -> None:
    devices = load_devices(DEVICES)

    assert [device.name for device in devices] == [
        "cisco-iosxe-c9300",
        "cisco-iosxe-csr1000v",
    ]
    assert {device.platform for device in devices} == {"cisco-iosxe"}
    assert all(device.host for device in devices)


def test_device_list_rejects_duplicate_names(tmp_path: Path) -> None:
    path = tmp_path / "devices.json"
    path.write_text(
        '{"devices": ['
        '{"name": "lab-a", "platform": "cisco-iosxe", "host": "192.0.2.1"},'
        '{"name": "lab-a", "platform": "cisco-iosxe", "host": "192.0.2.2"}'
        "]}",
        encoding="utf-8",
    )

    with pytest.raises(LabConfigError, match="duplicated"):
        load_devices(path)


def test_device_list_rejects_whitespace_host(tmp_path: Path) -> None:
    path = tmp_path / "devices.json"
    path.write_text(
        '{"devices": ['
        '{"name": "lab-a", "platform": "cisco-iosxe", "host": "192.0.2.1 bad"}'
        "]}",
        encoding="utf-8",
    )

    with pytest.raises(LabConfigError, match="whitespace"):
        load_devices(path)


def test_build_targets_single_device_uses_env_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LAB_CISCO_HOST", "192.0.2.10")

    targets = build_targets(_args(name="cisco-iosxe-c9300"))

    assert [target.name for target in targets] == ["cisco-iosxe-c9300"]
    assert targets[0].host == "192.0.2.10"
    assert targets[0].catalog_path.name == "cisco-iosxe.json"


def test_build_targets_from_device_file() -> None:
    targets = build_targets(_args(devices=DEVICES))

    assert [target.name for target in targets] == [
        "cisco-iosxe-c9300",
        "cisco-iosxe-csr1000v",
    ]
    assert all(target.platform == "cisco-iosxe" for target in targets)


def test_build_targets_filters_one_device() -> None:
    targets = build_targets(
        _args(devices=DEVICES, device="cisco-iosxe-csr1000v")
    )

    assert [target.name for target in targets] == ["cisco-iosxe-csr1000v"]


def test_build_targets_rejects_mixed_options() -> None:
    with pytest.raises(ValueError, match="cannot be combined"):
        build_targets(_args(devices=DEVICES, host="192.0.2.99"))


def test_build_targets_requires_device_list_for_filter() -> None:
    with pytest.raises(ValueError, match="requires --devices"):
        build_targets(_args(device="cisco-iosxe-c9300"))


def test_build_targets_requires_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LAB_CISCO_HOST", raising=False)

    with pytest.raises(ValueError, match="LAB_CISCO_HOST"):
        build_targets(_args())


def _args(**overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "platform": "cisco-iosxe",
        "name": None,
        "devices": None,
        "device": None,
        "catalog": None,
        "host": None,
    }
    values.update(overrides)
    return argparse.Namespace(**values)

