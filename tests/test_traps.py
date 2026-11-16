"""SNMP trap decoding and alert payload mapping."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.traps import listener
from app.traps.listener import (
    IF_DESCR,
    IF_INDEX,
    LINK_DOWN,
    LINK_UP,
    TRAP_OID,
    build_alert,
    parse_varbinds,
)
from pysnmp.proto.api import v2c

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


def _varbinds(*pairs: tuple[str, v2c.ObjectIdentifier | v2c.OctetString | v2c.Integer]):
    pdu = v2c.TrapPDU()
    v2c.apiTrapPDU.set_defaults(pdu)
    v2c.apiTrapPDU.set_varbinds(
        pdu,
        [
            (v2c.ObjectIdentifier(TRAP_OID), v2c.ObjectIdentifier(LINK_DOWN)),
            *[(v2c.ObjectIdentifier(oid), value) for oid, value in pairs],
        ],
    )
    return v2c.apiTrapPDU.get_varbinds(pdu)


@pytest.mark.parametrize(
    ("trap_oid", "kind"),
    [
        (LINK_DOWN, "link_down"),
        (LINK_UP, "link_up"),
        ("1.3.6.1.4.1.9.9.719.0.1", "stack"),
        ("1.3.6.1.4.1.9.9.500.0.1", "stack"),
        ("1.3.6.1.4.1.9.9.13.3.0.1", "power"),
    ],
)
def test_parse_varbinds_classifies_supported_traps(trap_oid, kind):
    pdu = v2c.TrapPDU()
    v2c.apiTrapPDU.set_defaults(pdu)
    v2c.apiTrapPDU.set_varbinds(
        pdu,
        [
            (v2c.ObjectIdentifier(TRAP_OID), v2c.ObjectIdentifier(trap_oid)),
            (
                v2c.ObjectIdentifier(IF_DESCR + ".1"),
                v2c.OctetString("GigabitEthernet1"),
            ),
        ],
    )

    event = parse_varbinds(v2c.apiTrapPDU.get_varbinds(pdu))

    assert event is not None
    assert event.kind == kind
    assert event.trap_oid == trap_oid
    assert event.interface == "GigabitEthernet1"


def test_parse_varbinds_uses_if_index_and_ignores_unknown_traps():
    event = parse_varbinds(
        _varbinds((IF_INDEX + ".7", v2c.Integer(7))),
    )
    assert event is not None
    assert event.interface == "ifIndex 7"

    pdu = v2c.TrapPDU()
    v2c.apiTrapPDU.set_defaults(pdu)
    v2c.apiTrapPDU.set_varbinds(
        pdu,
        [
            (
                v2c.ObjectIdentifier(TRAP_OID),
                v2c.ObjectIdentifier("1.3.6.1.4.1.9.9.999.0.1"),
            )
        ],
    )
    assert parse_varbinds(v2c.apiTrapPDU.get_varbinds(pdu)) is None


def test_build_alert_link_down_and_up_share_labels():
    down = parse_varbinds(
        _varbinds((IF_DESCR + ".1", v2c.OctetString("GigabitEthernet1")))
    )
    assert down is not None
    firing = build_alert(down, None, "192.0.2.10", now=NOW)
    assert firing is not None
    assert firing["labels"] == {
        "alertname": "TrapLinkDown",
        "severity": "warning",
        "device": "192.0.2.10",
        "source": "snmp_trap",
        "interface": "GigabitEthernet1",
    }
    assert firing["startsAt"] == "2026-11-16T12:00:00Z"
    assert "endsAt" not in firing

    pdu = v2c.TrapPDU()
    v2c.apiTrapPDU.set_defaults(pdu)
    v2c.apiTrapPDU.set_varbinds(
        pdu,
        [
            (v2c.ObjectIdentifier(TRAP_OID), v2c.ObjectIdentifier(LINK_UP)),
            (
                v2c.ObjectIdentifier(IF_DESCR + ".1"),
                v2c.OctetString("GigabitEthernet1"),
            ),
        ],
    )
    up = parse_varbinds(v2c.apiTrapPDU.get_varbinds(pdu))
    assert up is not None
    resolved = build_alert(up, None, "192.0.2.10", now=NOW)
    assert resolved is not None
    assert resolved["labels"] == firing["labels"]
    assert resolved["endsAt"] == resolved["startsAt"]


def test_build_alert_adds_inventory_and_parent_labels():
    device = SimpleNamespace(
        name="edge-sw1",
        public_id=uuid4(),
        site=SimpleNamespace(code="HQ"),
        parent=SimpleNamespace(public_id=uuid4()),
    )
    event = listener.TrapEvent(
        kind="stack",
        trap_oid="1.3.6.1.4.1.9.9.719.0.1",
        interface=None,
        description="stack change",
    )

    alert = build_alert(event, device, "192.0.2.20", now=NOW)

    assert alert is not None
    assert alert["labels"]["device"] == "edge-sw1"
    assert alert["labels"]["device_id"] == str(device.public_id)
    assert alert["labels"]["site"] == "HQ"
    assert alert["labels"]["parent_device_id"] == str(device.parent.public_id)
    assert alert["endsAt"] == "2026-11-16T12:05:00Z"
