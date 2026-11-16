"""Pure helpers for turning a live SNMP walk into an snmpsim fixture.

The network I/O lives in ``backend/scripts/capture_snmp_walk.py``. Keeping the
encoding, validation and rendering here makes the format easy to unit-test and
keeps the fixture output deterministic.

Record format (snmpsim ``.snmprec``): ``OID|TAG|VALUE`` where ``TAG`` is the
ASN.1 tag number, plus the ``x`` suffix for hex-encoded octet strings.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

#: pyasn1 marks application-specific types with this tag class.
_APPLICATION_TAG_CLASS = 64
#: Tag used by snmpsim for hex-encoded OCTET STRING values.
_OCTET_STRING_TAG = 4
#: ASN.1 OBJECT IDENTIFIER tag.
_OBJECT_IDENTIFIER_TAG = 6

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_OID_RE = re.compile(r"^\d+(?:\.\d+)+$")
_PLAIN_BYTES = frozenset(range(32, 127))


class LabConfigError(ValueError):
    """Raised when a lab capture config file is missing or malformed."""


class WalkCatalogError(LabConfigError):
    """Raised when a walk catalog is missing, unreadable or malformed."""


@dataclass(frozen=True)
class OidGroup:
    """One subtree captured in a single walk."""

    name: str
    oid: str


@dataclass(frozen=True)
class WalkCatalog:
    """The OIDs a platform walk should contain."""

    platform: str
    groups: tuple[OidGroup, ...]


@dataclass(frozen=True)
class LabDevice:
    """One lab target in a multi-device capture run.

    Carries no credentials: those stay in ``.env.lab`` and are shared by the
    whole lab. ``name`` becomes the fixture name, so two devices of the same
    platform never overwrite each other.
    """

    name: str
    platform: str
    host: str


@dataclass(frozen=True)
class WalkRecord:
    """One ``.snmprec`` line."""

    oid: str
    tag: str
    value: str

    def render(self) -> str:
        return f"{self.oid}|{self.tag}|{self.value}"


def load_catalog(path: Path) -> WalkCatalog:
    """Load and validate a JSON walk catalog.

    The catalog is a list of named OID subtrees, so a capture only walks what
    the profiles actually need instead of dumping an entire device.
    """

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise WalkCatalogError(f"cannot read catalog {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise WalkCatalogError(f"catalog {path} is not valid JSON: {exc}") from exc

    if not isinstance(raw, dict):
        raise WalkCatalogError(f"catalog {path} must be a JSON object")

    platform = raw.get("platform")
    if not isinstance(platform, str) or not _NAME_RE.fullmatch(platform):
        raise WalkCatalogError(
            f"catalog {path}: 'platform' must be a lowercase slug"
        )

    entries = raw.get("oids")
    if not isinstance(entries, list) or not entries:
        raise WalkCatalogError(f"catalog {path}: 'oids' must be a non-empty list")

    groups: list[OidGroup] = []
    names: set[str] = set()
    oids: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"catalog {path}: oids[{index}]"
        if not isinstance(entry, dict):
            raise WalkCatalogError(f"{where} must be an object")
        name = entry.get("name")
        oid = entry.get("oid")
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise WalkCatalogError(f"{where}.name must be a lowercase slug")
        if not isinstance(oid, str) or not _OID_RE.fullmatch(oid):
            raise WalkCatalogError(f"{where}.oid must be a dotted numeric OID")
        if name in names:
            raise WalkCatalogError(f"{where}.name {name!r} is duplicated")
        if oid in oids:
            raise WalkCatalogError(f"{where}.oid {oid!r} is duplicated")
        names.add(name)
        oids.add(oid)
        groups.append(OidGroup(name=name, oid=oid))

    return WalkCatalog(platform=platform, groups=tuple(groups))


def load_devices(path: Path) -> tuple[LabDevice, ...]:
    """Load and validate a multi-device capture list.

    The file holds names, platforms and addresses only. Credentials stay in
    ``.env.lab`` so a device list is safe to keep under the ignored ``.lab/``
    directory and can be regenerated for any lab.
    """

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise LabConfigError(f"cannot read device list {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise LabConfigError(
            f"device list {path} is not valid JSON: {exc}"
        ) from exc

    if not isinstance(raw, dict):
        raise LabConfigError(f"device list {path} must be a JSON object")

    entries = raw.get("devices")
    if not isinstance(entries, list) or not entries:
        raise LabConfigError(
            f"device list {path}: 'devices' must be a non-empty list"
        )

    devices: list[LabDevice] = []
    names: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"device list {path}: devices[{index}]"
        if not isinstance(entry, dict):
            raise LabConfigError(f"{where} must be an object")

        name = entry.get("name")
        platform = entry.get("platform")
        host = entry.get("host")
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise LabConfigError(f"{where}.name must be a lowercase slug")
        if not isinstance(platform, str) or not _NAME_RE.fullmatch(platform):
            raise LabConfigError(f"{where}.platform must be a lowercase slug")
        if not isinstance(host, str) or not host.strip():
            raise LabConfigError(f"{where}.host must be a non-empty string")
        host = host.strip()
        if any(character.isspace() for character in host):
            raise LabConfigError(f"{where}.host must not contain whitespace")
        if name in names:
            raise LabConfigError(f"{where}.name {name!r} is duplicated")

        names.add(name)
        devices.append(LabDevice(name=name, platform=platform, host=host))

    return tuple(devices)


def encode_value(value: Any) -> tuple[str, str]:
    """Encode one pysnmp value as ``(snmpsim tag, value text)``.

    Octet strings that are not printable ASCII, or that contain the record
    separator, are hex-encoded so a device banner can never corrupt a walk.
    """

    tag = _tag_number(value)
    if tag == _OCTET_STRING_TAG:
        return _encode_octets(bytes(value.asOctets()))
    if tag == _OBJECT_IDENTIFIER_TAG:
        return str(tag), oid_text(value)
    return str(tag), str(value.prettyPrint())


def render_walk(
    records: Iterable[WalkRecord],
    *,
    platform: str,
    catalog_name: str,
    device: str | None = None,
    context: str | None = None,
    captured_at: datetime | None = None,
) -> str:
    """Render records as a sorted, de-duplicated ``.snmprec`` document.

    The header deliberately records only the device label, platform, catalog
    name, capture time and optional SNMP context. Hostnames, addresses and
    credentials are never written to the fixture.
    """

    if not _NAME_RE.fullmatch(platform):
        raise ValueError(f"invalid platform name: {platform!r}")
    if not _NAME_RE.fullmatch(catalog_name):
        raise ValueError(f"invalid catalog name: {catalog_name!r}")
    if device is not None and not _NAME_RE.fullmatch(device):
        raise ValueError(f"invalid device name: {device!r}")

    unique: dict[str, WalkRecord] = {record.oid: record for record in records}
    ordered = sorted(unique.values(), key=_oid_sort_key)
    if not ordered:
        raise ValueError("refusing to render an empty walk")

    moment = captured_at or datetime.now(UTC)
    lines = [
        "# MGKK SNMP walk for profile tests; replay with snmpsim.",
        f"# platform: {platform}",
    ]
    if device:
        lines.append(f"# device: {device}")
    lines.extend(
        [
            f"# catalog: {catalog_name}",
            f"# captured: {moment.astimezone(UTC).replace(microsecond=0).isoformat()}",
        ]
    )
    if context:
        lines.append(f"# context: {context}")
    lines.extend(record.render() for record in ordered)
    return "\n".join(lines) + "\n"


def oid_text(identity: Any) -> str:
    """Return a numeric dotted OID.

    pysnmp resolves OIDs to symbolic names once MIBs are loaded, so fixtures
    must render the numeric form explicitly.
    """

    return ".".join(str(part) for part in identity)


def walk_filename(name: str, context: str | None = None) -> str:
    """Return the fixture filename for a walk, one file per SNMP context."""

    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"invalid walk name: {name!r}")
    if not context:
        return f"{name}.snmprec"
    slug = re.sub(r"[^a-z0-9]+", "-", context.lower()).strip("-")
    if not slug:
        raise ValueError(f"context {context!r} has no usable filename characters")
    return f"{name}--{slug}.snmprec"


def _tag_number(value: Any) -> int:
    tag = value.tagSet[-1]
    tag_class = int(tag.tagClass)
    tag_id = int(tag.tagId)
    if tag_class == _APPLICATION_TAG_CLASS:
        return _APPLICATION_TAG_CLASS + tag_id
    if tag_class != 0:
        raise ValueError(
            f"unsupported ASN.1 tag class {tag_class} for value {type(value).__name__}"
        )
    return tag_id


def _encode_octets(raw: bytes) -> tuple[str, str]:
    if not raw:
        return "4", ""
    if any(byte not in _PLAIN_BYTES for byte in raw):
        return "4x", raw.hex()
    text = raw.decode("ascii")
    if text != text.strip() or "|" in text or "\\" in text:
        return "4x", raw.hex()
    return "4", text


def _oid_sort_key(record: WalkRecord) -> tuple[int, ...]:
    return tuple(int(part) for part in record.oid.split("."))
