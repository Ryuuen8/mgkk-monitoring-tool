"""Provision generic SNMP test targets backed by scaled snmpsim containers."""

from __future__ import annotations

import argparse
import asyncio
import json
from ipaddress import ip_address
from pathlib import Path

from app.db.session import SessionLocal
from app.models import CollectorType, Device, DeviceCheckType, Site
from app.models.credentials import CredentialProfile, CredentialType
from app.services.credentials import encrypt_secret
from sqlalchemy import select


async def provision(ips: list[str], count: int, interval: int) -> None:
    selected = [str(ip_address(value)) for value in ips[:count]]
    if len(selected) != count or len(set(selected)) != count:
        raise SystemExit(f"need {count} unique simulator IPs, received {len(selected)}")

    async with SessionLocal() as session:
        site = await session.scalar(select(Site).where(Site.code == "PHASE6"))
        if site is None:
            site = Site(code="PHASE6", name="Phase 6 simulator lab")
            session.add(site)
            await session.flush()

        credential = await session.scalar(
            select(CredentialProfile).where(
                CredentialProfile.name == "phase6-snmpsim-public"
            )
        )
        if credential is None:
            credential = CredentialProfile(
                name="phase6-snmpsim-public",
                credential_type=CredentialType.SNMP_V2C,
                secret_ciphertext=encrypt_secret("public"),
                port=161,
            )
            session.add(credential)
            await session.flush()

        for index, address in enumerate(selected, start=1):
            name = f"phase6-sim-{index:03d}"
            device = await session.scalar(select(Device).where(Device.name == name))
            if device is None:
                device = Device(
                    site_id=site.id,
                    name=name,
                    mgmt_ip=address,
                    check_type=DeviceCheckType.SNMP,
                    collector=CollectorType.GENERIC,
                    credential_profile_id=credential.id,
                    profile="phase6-snmpsim",
                    profile_pinned=True,
                    poll_interval_seconds=interval,
                )
                session.add(device)
            else:
                device.mgmt_ip = address
                device.check_type = DeviceCheckType.SNMP
                device.collector = CollectorType.GENERIC
                device.credential_profile_id = credential.id
                device.profile = "phase6-snmpsim"
                device.profile_pinned = True
                device.poll_interval_seconds = interval

        await session.commit()
    print(f"provisioned {count} snmpsim device(s), poll interval={interval}s")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ips-file", type=Path, required=True)
    parser.add_argument("--count", type=int, choices=(100, 200), required=True)
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args()
    ips = json.loads(args.ips_file.read_text(encoding="utf-8"))
    if not isinstance(ips, list) or not all(isinstance(item, str) for item in ips):
        raise SystemExit("--ips-file must contain a JSON array of IP strings")
    asyncio.run(provision(ips, args.count, args.interval))


if __name__ == "__main__":
    main()
