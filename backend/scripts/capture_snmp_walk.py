"""Capture a live SNMP walk into an snmpsim ``.snmprec`` fixture.

Run it against a lab device only:

    uv run python backend/scripts/capture_snmp_walk.py --platform cisco-iosxe

Credentials come from ``.env.lab`` (git-ignored) and are never printed or
written into the fixture. SNMPv3 authPriv is the default; pass ``--v2c`` for a
lab community string. Per-VLAN tables can be captured with
``--group bridge --context vlan-10``.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
# The script runs as a file, so make the application package importable.
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from app.lab.walks import (
    OidGroup,
    WalkCatalog,
    WalkRecord,
    encode_value,
    load_catalog,
    load_devices,
    oid_text,
    render_walk,
    walk_filename,
)

DEFAULT_PLATFORM = "cisco-iosxe"
DEFAULT_CATALOG_DIR = ROOT / "deploy" / "lab" / "walks"
DEFAULT_OUT_DIR = ROOT / "tests" / "fixtures" / "walks"


@dataclass(frozen=True)
class CaptureTarget:
    """One device to capture and the catalog that describes it."""

    name: str
    platform: str
    host: str
    catalog_path: Path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Capture lab SNMP walks for snmpsim replay tests.",
        epilog=(
            "Multi-device: copy deploy/lab/walks/devices.example.json to "
            ".lab/walks-devices.json, list your lab devices, then run with "
            "--devices .lab/walks-devices.json."
        ),
    )
    parser.add_argument(
        "--platform",
        default=DEFAULT_PLATFORM,
        help=f"catalog/platform name (default: {DEFAULT_PLATFORM})",
    )
    parser.add_argument(
        "--name",
        help="fixture label for a single device (default: the platform name)",
    )
    parser.add_argument(
        "--devices",
        type=Path,
        help="JSON device list for a multi-device capture",
    )
    parser.add_argument(
        "--device",
        help="only capture this device name from --devices",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        help="catalog JSON (default: deploy/lab/walks/<platform>.json)",
    )
    parser.add_argument(
        "--host",
        help="target address (default: LAB_CISCO_HOST from .env.lab)",
    )
    parser.add_argument("--port", type=int, default=161)
    parser.add_argument(
        "--v2c",
        action="store_true",
        help="use SNMPv2c instead of SNMPv3 authPriv",
    )
    parser.add_argument(
        "--context",
        action="append",
        default=[],
        help="SNMP context such as vlan-10 (repeatable)",
    )
    parser.add_argument(
        "--group",
        action="append",
        default=[],
        help="only capture these catalog groups (repeatable)",
    )
    parser.add_argument("--timeout", type=float, default=2.0)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run(args))
    except (OSError, RuntimeError, ValueError) as exc:
        print(
            f"walk capture failed: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1


async def run(args: argparse.Namespace) -> int:
    _validate_args(args)
    load_dotenv(ROOT / ".env.lab")

    targets = build_targets(args)
    _validate_credentials(v2c=args.v2c)
    catalogs: dict[Path, WalkCatalog] = {}
    plans: list[tuple[CaptureTarget, WalkCatalog, tuple[OidGroup, ...]]] = []
    for target in targets:
        catalog = catalogs.get(target.catalog_path)
        if catalog is None:
            catalog = load_catalog(target.catalog_path)
            catalogs[target.catalog_path] = catalog
        if catalog.platform != target.platform:
            raise ValueError(
                f"catalog {target.catalog_path} describes platform "
                f"{catalog.platform!r}, expected {target.platform!r}"
            )
        plans.append((target, catalog, select_groups(catalog, args.group)))

    contexts: list[str | None] = list(args.context) or [None]
    hlapi: Any = importlib.import_module("pysnmp.hlapi.v3arch.asyncio")
    engine = hlapi.SnmpEngine()
    try:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        for target, catalog, groups in plans:
            transport = await hlapi.UdpTransportTarget.create(
                (target.host, args.port),
                timeout=args.timeout,
                retries=args.retries,
            )
            for context in contexts:
                label = f" context {context}" if context else ""
                print(
                    f"Capturing {target.name} ({target.platform}){label} "
                    f"from {target.host} ..."
                )
                records = await capture_context(
                    hlapi, engine, transport, groups, context, v2c=args.v2c
                )
                if not records:
                    raise RuntimeError(
                        f"{target.name}: walk returned no objects; "
                        "check the SNMP view and credentials"
                    )
                destination = args.out_dir / walk_filename(
                    target.name, context
                )
                destination.write_text(
                    render_walk(
                        records,
                        platform=target.platform,
                        catalog_name=catalog.platform,
                        device=target.name,
                        context=context,
                    ),
                    encoding="utf-8",
                )
                print(f"  wrote {destination} ({len(records)} objects)")
    finally:
        engine.close_dispatcher()
    print(f"Captured {len(plans)} device(s) into {args.out_dir}")
    return 0


def build_targets(args: argparse.Namespace) -> list[CaptureTarget]:
    if args.devices is not None:
        if args.name or args.host or args.catalog:
            raise ValueError(
                "--devices cannot be combined with --name, --host or --catalog"
            )
        devices = load_devices(args.devices)
        if args.device:
            selected = [
                device for device in devices if device.name == args.device
            ]
            if not selected:
                available = ", ".join(device.name for device in devices)
                raise ValueError(
                    f"unknown device {args.device!r}; available: {available}"
                )
        else:
            selected = list(devices)
        return [
            CaptureTarget(
                name=device.name,
                platform=device.platform,
                host=device.host,
                catalog_path=DEFAULT_CATALOG_DIR / f"{device.platform}.json",
            )
            for device in selected
        ]

    if args.device:
        raise ValueError("--device requires --devices")

    host = args.host or os.getenv("LAB_CISCO_HOST", "").strip()
    if not host:
        raise ValueError(
            "LAB_CISCO_HOST is not set; add it to .env.lab, pass --host, "
            "or use --devices"
        )
    return [
        CaptureTarget(
            name=args.name or args.platform,
            platform=args.platform,
            host=host,
            catalog_path=(
                args.catalog
                or DEFAULT_CATALOG_DIR / f"{args.platform}.json"
            ),
        )
    ]


async def capture_context(
    hlapi: Any,
    engine: Any,
    target: Any,
    groups: Sequence[OidGroup],
    context: str | None,
    *,
    v2c: bool,
) -> list[WalkRecord]:
    auth = v2c_auth(hlapi, context) if v2c else v3_auth(hlapi)
    context_data = (
        hlapi.ContextData(contextName=context)
        if context
        else hlapi.ContextData()
    )
    records: list[WalkRecord] = []
    for group in groups:
        group_records = await walk_group(
            hlapi, engine, auth, target, context_data, group
        )
        if not group_records:
            print(f"  warning: {group.name} returned no objects")
        records.extend(group_records)
    return records


async def walk_group(
    hlapi: Any,
    engine: Any,
    auth: Any,
    target: Any,
    context_data: Any,
    group: OidGroup,
) -> list[WalkRecord]:
    records: list[WalkRecord] = []
    async for indication, error_status, _, var_binds in hlapi.walk_cmd(
        engine,
        auth,
        target,
        context_data,
        hlapi.ObjectType(hlapi.ObjectIdentity(group.oid)),
        lexicographicMode=False,
    ):
        if indication:
            raise OSError(
                f"SNMP walk of {group.name} ({group.oid}) failed: {indication}"
            )
        if error_status:
            raise OSError(
                f"SNMP walk of {group.name} ({group.oid}) failed: "
                f"{error_status.prettyPrint()}"
            )
        for name, value in var_binds:
            tag, text = encode_value(value)
            records.append(
                WalkRecord(
                    oid=oid_text(name),
                    tag=tag,
                    value=text,
                )
            )
    return records


def select_groups(
    catalog: WalkCatalog, names: Sequence[str]
) -> tuple[OidGroup, ...]:
    if not names:
        return catalog.groups
    index = {group.name: group for group in catalog.groups}
    missing = sorted({name for name in names if name not in index})
    if missing:
        raise ValueError(
            f"unknown catalog group(s): {', '.join(missing)}; "
            f"available: {', '.join(sorted(index))}"
        )
    selected: list[OidGroup] = []
    for name in names:
        group = index[name]
        if group not in selected:
            selected.append(group)
    return tuple(selected)


def v2c_auth(hlapi: Any, context: str | None) -> Any:
    base = _v2c_community()
    community = f"{base}@{context}" if context else base
    return hlapi.CommunityData(community, mpModel=1)


def v3_auth(hlapi: Any) -> Any:
    user, auth_key, privacy_key = _v3_credentials()
    return hlapi.UsmUserData(
        user,
        authKey=auth_key,
        privKey=privacy_key,
        authProtocol=hlapi.usmHMACSHAAuthProtocol,
        privProtocol=hlapi.usmAesCfb128Protocol,
    )


def _v2c_community() -> str:
    return os.getenv("LAB_CISCO_V2C_COMMUNITY", "").strip() or _required_env(
        "LAB_SNMP_V2C_COMMUNITY"
    )


def _v3_credentials() -> tuple[str, str, str]:
    user = os.getenv("LAB_CISCO_SNMP_V3_USER", "").strip() or _required_env(
        "LAB_SNMP_V3_USER"
    )
    return (
        user,
        _required_env("LAB_SNMP_V3_AUTH_PASSPHRASE"),
        _required_env("LAB_SNMP_V3_PRIV_PASSPHRASE"),
    )


def _validate_credentials(*, v2c: bool) -> None:
    if v2c:
        _v2c_community()
    else:
        _v3_credentials()


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(
            f"{name} is required; add it to .env.lab or the environment"
        )
    return value


def _validate_args(args: argparse.Namespace) -> None:
    if not 1 <= args.port <= 65535:
        raise ValueError("--port must be between 1 and 65535")
    if args.timeout <= 0:
        raise ValueError("--timeout must be positive")
    if args.retries < 0:
        raise ValueError("--retries cannot be negative")


if __name__ == "__main__":
    raise SystemExit(main())
