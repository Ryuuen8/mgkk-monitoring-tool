import asyncio
import json
import math
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import device_groups as groups_crud
from app.crud import sites as sites_crud
from app.db.session import get_session
from app.models import (
    CollectorType,
    CredentialProfile,
    CredentialType,
    Device,
    DeviceCheckType,
    DeviceGroup,
    DeviceNeighbor,
    MacEntry,
    NetworkInterface,
    OsFamily,
    Site,
    TopologyLink,
)
from app.profiles import BASELINE_PROFILE, get_registry
from app.profiles.detection import detect_device_profile
from app.schemas.common import Page
from app.schemas.device_group import DeviceGroupCreate, DeviceGroupUpdate
from app.schemas.interface import (
    BandwidthRangeHours,
    BandwidthSummary,
    DeviceBandwidth,
    InterfaceMetrics,
    InterfaceSummaryRead,
    LinkSpeedOverrideUpdate,
    NetworkInterfaceRead,
)
from app.schemas.metrics import DeviceMetricResponse, MetricPoint
from app.schemas.profiles import (
    ProfileCoverageDevice,
    ProfileCoverageEntry,
    ProfileCoverageRead,
)
from app.schemas.site import SiteCreate, SiteUpdate
from app.schemas.v1 import (
    CollectorV1,
    DeviceGroupV1Read,
    DeviceHealthSeries,
    DeviceHostMetrics,
    DeviceHostSensor,
    DeviceMetricSeries,
    DeviceV1Create,
    DeviceV1Read,
    DeviceV1Status,
    DeviceV1Update,
    ErrorResponse,
    InterfaceAttachmentV1Read,
    InterfaceConnectivityV1Read,
    NeighborV1Read,
    SiteV1Read,
    TopologyLinkV1Read,
    TopologyNodeV1Read,
    TopologyV1Read,
)
from app.security import (
    Principal,
    require_admin,
    require_authenticated,
    require_operator,
    require_viewer,
)
from app.services import prometheus
from app.services.audit import record_audit

router = APIRouter(prefix="/api/v1", tags=["v1"])


_COLLECTOR_FROM_V1: dict[str, CollectorType] = {
    "generic_snmp": CollectorType.GENERIC,
    "mikrotik": CollectorType.MIKROTIK,
    "cisco": CollectorType.CISCO,
}

_COLLECTOR_TO_V1: dict[CollectorType, CollectorV1] = {
    CollectorType.GENERIC: "generic_snmp",
    CollectorType.MIKROTIK: "mikrotik",
    CollectorType.CISCO: "cisco",
}


def _collector_to_v1(value: CollectorType) -> CollectorV1:
    return _COLLECTOR_TO_V1.get(value, "generic_snmp")


def _collector_from_v1(value: str) -> CollectorType:
    try:
        return _COLLECTOR_FROM_V1[value]
    except KeyError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "collector must be generic_snmp, mikrotik, or cisco",
        ) from None


def _device_read(
    device: Device,
    site_id: UUID,
    parent_id: UUID | None = None,
    parent_name: str | None = None,
) -> DeviceV1Read:
    return DeviceV1Read(
        id=device.public_id,
        site_id=site_id,
        name=device.name,
        ip_address=str(device.mgmt_ip),
        mac_address=str(device.mac) if device.mac is not None else None,
        collector=_collector_to_v1(device.collector),
        device_type=device.device_type,
        check_type=device.check_type,
        credential_profile_id=device.credential_profile_id,
        ssh_credential_profile_id=device.ssh_credential_profile_id,
        vendor=device.vendor,
        model=device.model,
        os_family=device.os_family,
        os_version=device.os_version,
        serial_number=device.serial_number,
        profile=device.profile,
        profile_pinned=device.profile_pinned,
        basic_metrics_only=device.basic_metrics_only,
        ping_count=device.ping_count,
        ping_timeout_seconds=device.ping_timeout_seconds,
        parent_device_id=parent_id,
        parent_name=parent_name,
        active=device.is_active,
        cpu_usage_percent=device.cpu_usage_percent,
        memory_total_bytes=device.memory_total_bytes,
        memory_used_bytes=device.memory_used_bytes,
        disk_total_bytes=device.disk_total_bytes,
        disk_used_bytes=device.disk_used_bytes,
        temperature_celsius=device.temperature_celsius,
        voltage_volts=device.voltage_volts,
        fan_speed_rpm=device.fan_speed_rpm,
        fans_ok=device.fans_ok,
        power_supplies_ok=device.power_supplies_ok,
        power_supplies_total=device.power_supplies_total,
        power_supplies_failed=device.power_supplies_failed,
        uptime_seconds=device.uptime_seconds,
        dhcp_lease_count=device.dhcp_lease_count,
        arp_entry_count=device.arp_entry_count,
        created_at=device.created_at,
        updated_at=device.updated_at,
    )


async def _parent_ref(
    session: AsyncSession, device: Device
) -> tuple[UUID | None, str | None]:
    if device.parent_device_id is None:
        return None, None
    parent = await session.scalar(
        select(Device).where(Device.id == device.parent_device_id)
    )
    if parent is None:
        return None, None
    return parent.public_id, parent.name


async def _get_device(session: AsyncSession, public_id: UUID) -> Device | None:
    return await session.scalar(
        select(Device).where(Device.public_id == public_id)
    )


async def _get_site(session: AsyncSession, public_id: UUID) -> Site | None:
    return await session.scalar(select(Site).where(Site.public_id == public_id))


async def _get_group(
    session: AsyncSession, public_id: UUID
) -> DeviceGroup | None:
    return await session.scalar(
        select(DeviceGroup).where(DeviceGroup.public_id == public_id)
    )


async def _check_mac(
    session: AsyncSession, mac: str | None, *, excluding: int | None = None
) -> None:
    if mac is None:
        return
    statement = select(Device.id).where(Device.mac == mac)
    if excluding is not None:
        statement = statement.where(Device.id != excluding)
    if await session.scalar(statement) is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "a device with this MAC address already exists",
        )


async def _resolve_parent(
    session: AsyncSession, parent_id: UUID | None, *, excluding: int | None = None
) -> int | None:
    if parent_id is None:
        return None
    parent = await _get_device(session, parent_id)
    if parent is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "parent device not found"
        )
    if excluding is not None and parent.id == excluding:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "device cannot be its own parent",
        )
    if excluding is not None:
        ancestor_id = parent.parent_device_id
        seen = {parent.id}
        while ancestor_id is not None:
            if ancestor_id == excluding:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "parent relationship would create a cycle",
                )
            if ancestor_id in seen:
                break
            seen.add(ancestor_id)
            ancestor_id = await session.scalar(
                select(Device.parent_device_id).where(Device.id == ancestor_id)
            )
    return parent.id


async def _validate_device_check(
    session: AsyncSession,
    check_type: DeviceCheckType,
    profile_id: int | None,
    collector: CollectorType,
) -> CredentialProfile | None:
    if check_type is DeviceCheckType.PING_ONLY:
        if profile_id is not None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "ping-only checks must not have a credential profile",
            )
        return None
    if profile_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "this check type requires a credential profile",
        )
    profile = await session.get(CredentialProfile, profile_id)
    if profile is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "credential profile not found"
        )
    valid = (
        profile.credential_type
        in {CredentialType.SNMP_V2C, CredentialType.SNMP_V3}
        if check_type is DeviceCheckType.SNMP
        else profile.credential_type is CredentialType.ROUTEROS_API
        and collector is CollectorType.MIKROTIK
        if check_type is DeviceCheckType.ROUTEROS_API
        else profile.credential_type is CredentialType.CISCO_RESTCONF
        and collector is CollectorType.CISCO
    )
    if not valid:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "credential profile type does not match the device check type and collector",
        )
    return profile


async def _validate_ssh_profile(
    session: AsyncSession,
    check_type: DeviceCheckType,
    profile_id: int | None,
) -> CredentialProfile | None:
    if profile_id is None:
        return None
    if check_type is not DeviceCheckType.SNMP:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "SSH collection requires an SNMP check type",
        )
    profile = await session.get(CredentialProfile, profile_id)
    if profile is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "SSH credential profile not found"
        )
    if profile.credential_type not in {
        CredentialType.SSH,
        CredentialType.CISCO_SSH,
    }:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "SSH collection requires an SSH credential profile",
        )
    return profile


async def _build_device_read(
    session: AsyncSession, device: Device
) -> DeviceV1Read:
    site = await session.get(Site, device.site_id)
    if site is None:  # pragma: no cover - FK constraint guarantees a site
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "device site is missing"
        )
    parent_id, parent_name = await _parent_ref(session, device)
    return _device_read(device, site.public_id, parent_id, parent_name)


@router.get(
    "/profiles/coverage",
    response_model=ProfileCoverageRead,
    dependencies=[Depends(require_viewer)],
)
async def profile_coverage(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProfileCoverageRead:
    registry = get_registry()
    entries = {
        name: ProfileCoverageEntry(
            name=name, known=True, device_count=0, devices=[]
        )
        for name in registry.profiles
    }
    unassigned: list[ProfileCoverageDevice] = []

    rows = (
        await session.execute(
            select(Device, Site)
            .join(Site, Device.site_id == Site.id)
            .order_by(Device.name, Device.id)
        )
    ).all()
    for device, site in rows:
        item = ProfileCoverageDevice(
            device_id=device.public_id,
            name=device.name,
            site_code=site.code,
            profile=device.profile,
            profile_pinned=device.profile_pinned,
            basic_metrics_only=device.basic_metrics_only,
        )
        if device.profile is None:
            unassigned.append(item)
            continue
        entry = entries.get(device.profile)
        if entry is None:
            entry = ProfileCoverageEntry(
                name=device.profile, known=False, device_count=0, devices=[]
            )
            entries[device.profile] = entry
        entry.devices.append(item)
        entry.device_count += 1

    return ProfileCoverageRead(
        profiles=sorted(
            entries.values(), key=lambda entry: (not entry.known, entry.name)
        ),
        unassigned=unassigned,
        basic_metrics_only=[
            item
            for entry in entries.values()
            for item in entry.devices
            if item.basic_metrics_only
        ]
        + [item for item in unassigned if item.basic_metrics_only],
    )


@router.get(
    "/sites",
    response_model=Page[SiteV1Read],
    dependencies=[Depends(require_viewer)],
)
async def list_sites(
    session: Annotated[AsyncSession, Depends(get_session)],
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[SiteV1Read]:
    rows, total = await sites_crud.list_sites(
        session, q=q, limit=limit, offset=offset
    )
    return Page(
        items=[SiteV1Read.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/sites",
    response_model=SiteV1Read,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_site(
    payload: SiteCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> SiteV1Read:
    try:
        site = await sites_crud.create_site(session, payload)
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "a site with this code already exists"
        ) from None
    record_audit(
        session,
        principal,
        action="site.create",
        target_type="site",
        target_id=site.code,
        summary=f"Created site {site.code}",
        details={"code": site.code, "name": site.name},
    )
    await session.commit()
    return SiteV1Read.model_validate(site)


@router.get(
    "/sites/{site_id}",
    response_model=SiteV1Read,
    dependencies=[Depends(require_viewer)],
)
async def get_site(
    site_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> SiteV1Read:
    site = await _get_site(session, site_id)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "site not found")
    return SiteV1Read.model_validate(site)


@router.patch(
    "/sites/{site_id}",
    response_model=SiteV1Read,
    dependencies=[Depends(require_admin)],
)
async def update_site(
    site_id: UUID,
    payload: SiteUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> SiteV1Read:
    site = await _get_site(session, site_id)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "site not found")
    changes = payload.model_dump(exclude_unset=True)
    if any(
        changes.get(field) is None
        for field in ("code", "name", "timezone")
        if field in changes
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "code, name, and timezone may not be null",
        )
    try:
        site = await sites_crud.update_site(session, site, payload)
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "a site with this code already exists"
        ) from None
    record_audit(
        session,
        principal,
        action="site.update",
        target_type="site",
        target_id=site.code,
        summary=f"Updated site {site.code}",
        details={"fields": sorted(changes)},
    )
    await session.commit()
    return SiteV1Read.model_validate(site)


@router.delete(
    "/sites/{site_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def delete_site(
    site_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> None:
    site = await _get_site(session, site_id)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "site not found")
    record_audit(
        session,
        principal,
        action="site.delete",
        target_type="site",
        target_id=site.code,
        summary=f"Deleted site {site.code}",
        details={"code": site.code, "name": site.name},
    )
    try:
        await sites_crud.delete_site(session, site)
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "site still has devices; move or delete them first",
        ) from None


@router.get(
    "/groups",
    response_model=Page[DeviceGroupV1Read],
    dependencies=[Depends(require_viewer)],
)
async def list_groups(
    session: Annotated[AsyncSession, Depends(get_session)],
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[DeviceGroupV1Read]:
    rows, total = await groups_crud.list_groups(
        session, q=q, limit=limit, offset=offset
    )
    return Page(
        items=[DeviceGroupV1Read.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/groups",
    response_model=DeviceGroupV1Read,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_group(
    payload: DeviceGroupCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> DeviceGroupV1Read:
    try:
        group = await groups_crud.create_group(session, payload)
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "a group with this name already exists"
        ) from None
    record_audit(
        session,
        principal,
        action="group.create",
        target_type="group",
        target_id=group.name,
        summary=f"Created group {group.name}",
        details={"name": group.name},
    )
    await session.commit()
    return DeviceGroupV1Read.model_validate(group)


@router.get(
    "/groups/{group_id}",
    response_model=DeviceGroupV1Read,
    dependencies=[Depends(require_viewer)],
)
async def get_group(
    group_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DeviceGroupV1Read:
    group = await _get_group(session, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "group not found")
    return DeviceGroupV1Read.model_validate(group)


@router.patch(
    "/groups/{group_id}",
    response_model=DeviceGroupV1Read,
    dependencies=[Depends(require_admin)],
)
async def update_group(
    group_id: UUID,
    payload: DeviceGroupUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> DeviceGroupV1Read:
    group = await _get_group(session, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "group not found")
    if "name" in payload.model_fields_set and payload.name is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "name may not be null"
        )
    try:
        group = await groups_crud.update_group(session, group, payload)
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "a group with this name already exists"
        ) from None
    record_audit(
        session,
        principal,
        action="group.update",
        target_type="group",
        target_id=group.name,
        summary=f"Updated group {group.name}",
        details={"fields": sorted(payload.model_fields_set)},
    )
    await session.commit()
    return DeviceGroupV1Read.model_validate(group)


@router.delete(
    "/groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def delete_group(
    group_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> None:
    group = await _get_group(session, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "group not found")
    record_audit(
        session,
        principal,
        action="group.delete",
        target_type="group",
        target_id=group.name,
        summary=f"Deleted group {group.name}",
        details={"name": group.name},
    )
    await groups_crud.delete_group(session, group)


@router.get(
    "/devices",
    response_model=Page[DeviceV1Read],
    dependencies=[Depends(require_viewer)],
)
async def list_devices(
    session: Annotated[AsyncSession, Depends(get_session)],
    site_id: UUID | None = None,
    collector: str | None = None,
    active: bool | None = None,
    vendor: str | None = None,
    os_family: OsFamily | None = None,
    check_type: DeviceCheckType | None = None,
    group_id: UUID | None = None,
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[DeviceV1Read]:
    filters: list[Any] = []
    if site_id is not None:
        filters.append(
            Device.site_id.in_(
                select(Site.id).where(Site.public_id == site_id)
            )
        )
    if collector is not None:
        filters.append(Device.collector == _collector_from_v1(collector))
    if active is not None:
        filters.append(Device.is_active.is_(active))
    if vendor is not None:
        filters.append(func.lower(Device.vendor) == vendor.lower())
    if os_family is not None:
        filters.append(Device.os_family == os_family)
    if check_type is not None:
        filters.append(Device.check_type == check_type)
    if group_id is not None:
        filters.append(
            Device.groups.any(DeviceGroup.public_id == group_id)
        )
    if q is not None and q.strip():
        pattern = f"%{q.strip().lower()}%"
        filters.append(
            or_(
                func.lower(Device.name).like(pattern),
                func.lower(Device.hostname).like(pattern),
                func.lower(Device.vendor).like(pattern),
                func.lower(Device.model).like(pattern),
                func.host(Device.mgmt_ip).like(pattern),
            )
        )

    total = (
        await session.scalar(
            select(func.count()).select_from(Device).where(*filters)
        )
        or 0
    )
    rows = await session.scalars(
        select(Device)
        .where(*filters)
        .order_by(Device.name, Device.id)
        .limit(limit)
        .offset(offset)
    )
    items = [
        await _build_device_read(session, device) for device in rows
    ]
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/devices",
    response_model=DeviceV1Read,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_operator)],
)
async def create_device(
    payload: DeviceV1Create,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> DeviceV1Read:
    site = await _get_site(session, payload.site_id)
    if site is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "site not found")
    await _check_mac(session, payload.mac_address)
    parent_device_id = await _resolve_parent(session, payload.parent_device_id)
    collector_type = _collector_from_v1(payload.collector)
    credential_profile = await _validate_device_check(
        session,
        payload.check_type,
        payload.credential_profile_id,
        collector_type,
    )
    await _validate_ssh_profile(
        session, payload.check_type, payload.ssh_credential_profile_id
    )
    device = Device(
        site_id=site.id,
        name=payload.name,
        mgmt_ip=str(payload.ip_address),
        mac=payload.mac_address,
        collector=collector_type,
        device_type=payload.device_type,
        check_type=payload.check_type,
        credential_profile_id=payload.credential_profile_id,
        ssh_credential_profile_id=payload.ssh_credential_profile_id,
        vendor=payload.vendor,
        model=payload.model,
        os_family=payload.os_family,
        os_version=payload.os_version,
        serial_number=payload.serial_number,
        profile=payload.profile,
        # A supplied profile is a manual pick; detection must not overwrite it.
        profile_pinned=payload.profile is not None,
        basic_metrics_only=payload.profile == BASELINE_PROFILE,
        ping_count=payload.ping_count,
        ping_timeout_seconds=payload.ping_timeout_seconds,
        parent_device_id=parent_device_id,
        is_active=payload.active,
    )
    session.add(device)
    try:
        await session.commit()
        await session.refresh(device)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "device name or MAC address already exists"
        ) from None
    if (
        device.check_type is DeviceCheckType.SNMP
        and device.profile is None
        and credential_profile is not None
    ):
        detected = await detect_device_profile(
            str(device.mgmt_ip), credential_profile
        )
        device.profile = detected.profile
        device.basic_metrics_only = detected.basic_metrics_only
        await session.commit()
        await session.refresh(device)
    record_audit(
        session,
        principal,
        action="device.create",
        target_type="device",
        target_id=device.public_id,
        summary=f"Created device {device.name}",
        details={
            "name": device.name,
            "ip_address": str(device.mgmt_ip),
            "collector": device.collector.value,
            "check_type": device.check_type.value,
        },
    )
    await session.commit()
    return await _build_device_read(session, device)


@router.get(
    "/devices/status",
    response_model=list[DeviceV1Status],
    responses={502: {"model": ErrorResponse}},
    dependencies=[Depends(require_viewer)],
)
async def list_device_status(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[DeviceV1Status]:
    devices = await session.scalars(
        select(Device).where(Device.is_active.is_(True)).order_by(Device.name)
    )
    if prometheus.metrics_unavailable():
        return [_last_seen_device_status(device) for device in devices]
    try:
        up = _vector_values(await prometheus.query("device_up"))
        latency = _vector_values(await prometheus.query("device_latency_ms"))
        loss = _vector_values(await prometheus.query("packet_loss_percent"))
    except prometheus.PrometheusError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Prometheus metrics are unavailable"
        ) from exc
    return [
        DeviceV1Status(
            device_id=device.public_id,
            name=device.name,
            up=(
                None
                if str(device.public_id) not in up
                else up[str(device.public_id)] >= 1
            ),
            latency_ms=latency.get(str(device.public_id)),
            packet_loss_percent=loss.get(str(device.public_id)),
            last_seen_at=device.last_seen_at,
        )
        for device in devices
    ]


@router.get(
    "/devices/{device_id}/status",
    response_model=DeviceV1Status,
    responses={502: {"model": ErrorResponse}},
    dependencies=[Depends(require_viewer)],
)
async def get_device_status(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DeviceV1Status:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    try:
        return await _device_status(device)
    except prometheus.PrometheusError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Prometheus metrics are unavailable"
        ) from exc


def _prometheus_label(value: str) -> str:
    """Escape a Prometheus label value for use inside a selector."""
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _sample_float(sample: dict[str, Any]) -> float | None:
    try:
        return float(sample["value"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _host_labels_match(device: Device, labels: dict[str, Any]) -> bool:
    """Match a ``host_info`` sample to a device by management IP or name."""
    address = labels.get("ip")
    if address and str(address) == str(device.mgmt_ip):
        return True
    hostname = labels.get("hostname")
    if not hostname:
        return False
    names = {device.name.casefold()}
    if device.snmp_system_name:
        names.add(device.snmp_system_name.casefold())
    return str(hostname).casefold() in names


@router.get(
    "/devices/{device_id}/host-metrics",
    response_model=DeviceHostMetrics,
    dependencies=[Depends(require_viewer)],
)
async def get_device_host_metrics(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    range_hours: Annotated[int, Query(ge=1, le=720)] = 24,
) -> DeviceHostMetrics:
    """Return LibreHardwareMonitor readings when this device is the host.

    The host exporter publishes ``host_info{hostname,ip}``. A device is treated
    as the host only when one of those addresses or its hostname matches, so
    the panel stays empty for unrelated network gear. Prometheus outages are
    not errors here: the device page simply keeps its SNMP-only view.
    """
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")

    try:
        identities = await prometheus.query("host_info")
    except prometheus.PrometheusError:
        return DeviceHostMetrics(available=False)

    hostname: str | None = None
    for sample in identities:
        labels = sample.get("metric")
        if isinstance(labels, dict) and _host_labels_match(device, labels):
            value = labels.get("hostname")
            hostname = str(value) if value else None
            break
    if hostname is None:
        return DeviceHostMetrics(available=False)

    selector = f'hostname="{_prometheus_label(hostname)}"'
    end = datetime.now(UTC)
    start = end - timedelta(hours=range_hours)
    step_seconds = {1: 30, 24: 300, 168: 1800, 720: 3600}.get(range_hours, 300)
    try:
        cpu = await prometheus.query(f"host_cpu_temperature_celsius{{{selector}}}")
        sensor_samples = await prometheus.query(
            f"host_temperature_celsius{{{selector}}}"
        )
        reader = await prometheus.query(f"host_hardware_reader_ok{{{selector}}}")
        last_read = await prometheus.query(
            f"host_hardware_last_read_timestamp_seconds{{{selector}}}"
        )
        cpu_history = await prometheus.query_range(
            f"host_cpu_temperature_celsius{{{selector}}}",
            start=start,
            end=end,
            step_seconds=step_seconds,
        )
    except prometheus.PrometheusError:
        return DeviceHostMetrics(available=False)

    sensors: list[DeviceHostSensor] = []
    for sample in sensor_samples:
        labels = sample.get("metric") or {}
        value = _sample_float(sample)
        hardware = labels.get("hardware")
        sensor = labels.get("sensor")
        if value is None or not hardware or not sensor:
            continue
        sensors.append(
            DeviceHostSensor(
                hardware=str(hardware),
                sensor=str(sensor),
                value_celsius=round(value, 1),
            )
        )
    sensors.sort(key=lambda item: (item.hardware, item.sensor))

    cpu_value = cpu_hardware = cpu_sensor = None
    for sample in cpu:
        value = _sample_float(sample)
        if value is None or (cpu_value is not None and value <= cpu_value):
            continue
        labels = sample.get("metric") or {}
        cpu_value = round(value, 1)
        cpu_hardware = str(labels.get("hardware") or "") or None
        cpu_sensor = str(labels.get("sensor") or "") or None

    reader_value = next(
        (value for sample in reader if (value := _sample_float(sample)) is not None),
        None,
    )
    last_value = next(
        (
            value
            for sample in last_read
            if (value := _sample_float(sample)) is not None
        ),
        None,
    )

    return DeviceHostMetrics(
        available=True,
        hostname=hostname,
        cpu_temperature_celsius=cpu_value,
        cpu_hardware=cpu_hardware,
        cpu_sensor=cpu_sensor,
        reader_ok=None if reader_value is None else reader_value >= 1,
        last_read_at=(
            datetime.fromtimestamp(last_value, UTC)
            if last_value is not None and last_value > 0
            else None
        ),
        sensors=sensors,
        range_seconds=range_hours * 3600,
        step_seconds=step_seconds,
        cpu_history=_range_points(cpu_history),
    )


@router.get(
    "/devices/{device_id}",
    response_model=DeviceV1Read,
    dependencies=[Depends(require_viewer)],
)
async def get_device(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DeviceV1Read:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    return await _build_device_read(session, device)


@router.patch(
    "/devices/{device_id}",
    response_model=DeviceV1Read,
    dependencies=[Depends(require_operator)],
)
async def update_device(
    device_id: UUID,
    payload: DeviceV1Update,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> DeviceV1Read:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    changes = payload.model_dump(exclude_unset=True)
    if any(
        changes.get(field) is None
        for field in (
            "site_id",
            "name",
            "ip_address",
            "collector",
            "device_type",
            "check_type",
            "ping_count",
            "ping_timeout_seconds",
            "active",
        )
        if field in changes
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "required device fields may not be null",
        )
    if "site_id" in changes:
        site = await _get_site(session, changes["site_id"])
        if site is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "site not found"
            )
        changes["site_id"] = site.id
    mac = changes.get("mac_address", device.mac)
    await _check_mac(session, mac, excluding=device.id)
    collector_type = device.collector
    if "collector" in changes:
        collector_type = _collector_from_v1(changes["collector"])
    credential_profile = await _validate_device_check(
        session,
        changes.get("check_type", device.check_type),
        changes.get("credential_profile_id", device.credential_profile_id),
        collector_type,
    )
    await _validate_ssh_profile(
        session,
        changes.get("check_type", device.check_type),
        changes.get("ssh_credential_profile_id", device.ssh_credential_profile_id),
    )
    if "parent_device_id" in changes:
        device.parent_device_id = await _resolve_parent(
            session, changes["parent_device_id"], excluding=device.id
        )
    field_map = {
        "site_id": "site_id",
        "name": "name",
        "ip_address": "mgmt_ip",
        "mac_address": "mac",
        "vendor": "vendor",
        "model": "model",
        "os_family": "os_family",
        "os_version": "os_version",
        "serial_number": "serial_number",
        "profile": "profile",
        "ping_count": "ping_count",
        "ping_timeout_seconds": "ping_timeout_seconds",
        "active": "is_active",
        "device_type": "device_type",
        "check_type": "check_type",
        "credential_profile_id": "credential_profile_id",
        "ssh_credential_profile_id": "ssh_credential_profile_id",
    }
    for source, target in field_map.items():
        if source in changes:
            value = changes[source]
            setattr(device, target, str(value) if source == "ip_address" else value)
    if "profile" in changes:
        # Setting a profile pins it; clearing it re-runs detection.
        if device.profile is None:
            device.profile_pinned = False
            if (
                device.check_type is DeviceCheckType.SNMP
                and credential_profile is not None
            ):
                detected = await detect_device_profile(
                    str(device.mgmt_ip), credential_profile
                )
                device.profile = detected.profile
                device.basic_metrics_only = detected.basic_metrics_only
            else:
                device.basic_metrics_only = False
        else:
            device.profile_pinned = True
            device.basic_metrics_only = (
                device.profile == BASELINE_PROFILE
            )
    if "collector" in changes:
        device.collector = collector_type
    try:
        await session.commit()
        await session.refresh(device)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "device name or MAC address already exists"
        ) from None
    record_audit(
        session,
        principal,
        action="device.update",
        target_type="device",
        target_id=device.public_id,
        summary=f"Updated device {device.name}",
        details={"fields": sorted(payload.model_fields_set)},
    )
    await session.commit()
    return await _build_device_read(session, device)


@router.delete(
    "/devices/{device_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def delete_device(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> None:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    record_audit(
        session,
        principal,
        action="device.delete",
        target_type="device",
        target_id=device.public_id,
        summary=f"Deleted device {device.name}",
        details={"name": device.name, "ip_address": str(device.mgmt_ip)},
    )
    await session.delete(device)
    await session.commit()


@router.get(
    "/devices/{device_id}/interfaces",
    response_model=list[NetworkInterfaceRead],
    dependencies=[Depends(require_viewer)],
)
async def list_device_interfaces(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[NetworkInterfaceRead]:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    rows = await session.scalars(
        select(NetworkInterface)
        .where(NetworkInterface.device_id == device.id)
        .order_by(NetworkInterface.if_index)
    )
    return [NetworkInterfaceRead.model_validate(row) for row in rows]


@router.get(
    "/devices/{device_id}/neighbors",
    response_model=list[NeighborV1Read],
    dependencies=[Depends(require_viewer)],
)
async def list_device_neighbors(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[NeighborV1Read]:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    rows = await session.scalars(
        select(DeviceNeighbor)
        .where(DeviceNeighbor.device_id == device.id)
        .order_by(
            DeviceNeighbor.protocol,
            DeviceNeighbor.local_interface,
            DeviceNeighbor.id,
        )
    )
    return [NeighborV1Read.model_validate(row) for row in rows]


_CONNECTIVITY_MAC_LIMIT = 500
_CONNECTIVITY_MACS_PER_INTERFACE = 8


def _connectivity_key(name: str) -> str:
    return name.strip().lower()


@router.get(
    "/devices/{device_id}/connectivity",
    response_model=list[InterfaceConnectivityV1Read],
    dependencies=[Depends(require_viewer)],
)
async def get_device_connectivity(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[InterfaceConnectivityV1Read]:
    """Every interface with its status and what is attached to it.

    Neighbours discovered over CDP/LLDP take precedence; interfaces without a
    known neighbour show the most recently learned MAC addresses instead.
    """
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")

    interfaces = list(
        await session.scalars(
            select(NetworkInterface)
            .where(NetworkInterface.device_id == device.id)
            .order_by(NetworkInterface.if_index)
        )
    )
    neighbors = list(
        await session.scalars(
            select(DeviceNeighbor).where(DeviceNeighbor.device_id == device.id)
        )
    )
    macs = list(
        await session.scalars(
            select(MacEntry)
            .where(
                MacEntry.device_id == device.id,
                MacEntry.interface.is_not(None),
            )
            .order_by(MacEntry.last_seen_at.desc())
            .limit(_CONNECTIVITY_MAC_LIMIT)
        )
    )

    attachments: dict[str, list[InterfaceAttachmentV1Read]] = defaultdict(list)
    for neighbor in neighbors:
        attachments[_connectivity_key(neighbor.local_interface)].append(
            InterfaceAttachmentV1Read(
                kind="neighbor",
                protocol=neighbor.protocol,
                remote_name=neighbor.remote_device,
                remote_interface=neighbor.remote_interface,
                remote_platform=neighbor.remote_platform,
                remote_address=neighbor.remote_address,
                last_seen_at=neighbor.last_seen_at,
            )
        )
    for mac in macs:
        key = _connectivity_key(mac.interface or "")
        bucket = attachments[key]
        if bucket and bucket[0].kind == "neighbor":
            continue
        if len(bucket) >= _CONNECTIVITY_MACS_PER_INTERFACE:
            continue
        bucket.append(
            InterfaceAttachmentV1Read(
                kind="mac",
                mac=mac.mac,
                vlan_id=mac.vlan_id,
                last_seen_at=mac.last_seen_at,
            )
        )

    return [
        InterfaceConnectivityV1Read(
            interface_id=item.id,
            name=item.name,
            description=item.description,
            admin_status=item.admin_status,
            oper_status=item.oper_status,
            speed_bps=item.speed_bps,
            speed_override_bps=item.speed_override_bps,
            attachments=attachments.get(_connectivity_key(item.name), []),
        )
        for item in interfaces
    ]


async def _interface_utilization() -> dict[tuple[str, str], float]:
    """Latest in/out utilization per interface, in percent."""
    in_util, out_util = await asyncio.gather(
        prometheus.query("interface_in_utilization_ratio"),
        prometheus.query("interface_out_utilization_ratio"),
    )
    values: dict[tuple[str, str], float] = {}
    for result in [*in_util, *out_util]:
        metric = result.get("metric")
        sample = result.get("value")
        if (
            not isinstance(metric, dict)
            or not isinstance(sample, list)
            or len(sample) < 2
        ):
            continue
        device = metric.get("device")
        interface = metric.get("interface")
        if not isinstance(device, str) or not isinstance(interface, str):
            continue
        try:
            percent = float(sample[1]) * 100
        except (TypeError, ValueError):
            continue
        if math.isfinite(percent):
            key = (device, interface)
            values[key] = max(values.get(key, 0.0), percent)
    return values


@router.get(
    "/topology",
    response_model=TopologyV1Read,
    dependencies=[Depends(require_viewer)],
)
async def get_topology(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TopologyV1Read:
    """Map nodes and links from PostgreSQL, with live status and utilization.

    Prometheus being down must not hide the stored map, so metrics degrade to
    null and `metrics_available` reports it.
    """
    devices = list(
        await session.scalars(
            select(Device)
            .where(Device.is_active.is_(True))
            .order_by(Device.name)
        )
    )
    links = list(
        await session.scalars(select(TopologyLink).order_by(TopologyLink.id))
    )
    site_codes = {
        site.id: site.code for site in await session.scalars(select(Site))
    }

    device_up: dict[str, float] = {}
    utilization: dict[tuple[str, str], float] = {}
    metrics_available = not prometheus.metrics_unavailable()
    if metrics_available:
        try:
            device_up = _vector_values(await prometheus.query("device_up"))
            utilization = await _interface_utilization()
        except prometheus.PrometheusError:
            metrics_available = False

    nodes = {
        device.id: TopologyNodeV1Read(
            device_id=device.public_id,
            name=device.name,
            hostname=device.hostname,
            site=site_codes.get(device.site_id, ""),
            device_type=device.device_type,
            up=(
                _last_seen_device_up(device)
                if prometheus.metrics_unavailable()
                else (
                    None
                    if str(device.public_id) not in device_up
                    else device_up[str(device.public_id)] >= 1
                )
            ),
            last_seen_at=device.last_seen_at,
        )
        for device in devices
    }

    mapped: list[TopologyLinkV1Read] = []
    for row in links:
        source = nodes.get(row.source_device_id)
        if source is None:
            continue
        target = nodes.get(row.target_device_id) if row.target_device_id else None
        samples = [
            utilization.get((source.name, row.source_interface))
            if row.source_interface
            else None
        ]
        if target is not None and row.target_interface:
            samples.append(utilization.get((target.name, row.target_interface)))
        known = [value for value in samples if value is not None]
        mapped.append(
            TopologyLinkV1Read(
                id=row.id,
                source_device_id=source.device_id,
                source_interface=row.source_interface,
                target_device_id=target.device_id if target else None,
                target_interface=row.target_interface,
                target_name=row.target_name or (target.name if target else None),
                target_address=row.target_address,
                target_platform=row.target_platform,
                protocol=row.protocol,
                status=row.status,
                utilization_percent=max(known) if known else None,
                last_seen_at=row.last_seen_at,
            )
        )
    return TopologyV1Read(
        nodes=list(nodes.values()),
        links=mapped,
        metrics_available=metrics_available,
        generated_at=datetime.now(UTC),
    )


@router.get(
    "/devices/{device_id}/interfaces/summary",
    response_model=list[InterfaceSummaryRead],
    responses={502: {"model": ErrorResponse}},
    dependencies=[Depends(require_viewer)],
)
async def list_device_interface_summary(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[InterfaceSummaryRead]:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    site = await session.get(Site, device.site_id)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "site not found")
    rows = list(
        await session.scalars(
            select(NetworkInterface)
            .where(NetworkInterface.device_id == device.id)
            .order_by(NetworkInterface.if_index)
        )
    )
    if not rows:
        return []
    selector = f"device={json.dumps(device.name)},site={json.dumps(site.code)}"
    try:
        in_rate, out_rate, in_util, out_util = await asyncio.gather(
            prometheus.query(f"interface_in_bits_per_second{{{selector}}}"),
            prometheus.query(f"interface_out_bits_per_second{{{selector}}}"),
            prometheus.query(
                f"interface_in_utilization_ratio{{{selector}}} * 100"
            ),
            prometheus.query(
                f"interface_out_utilization_ratio{{{selector}}} * 100"
            ),
        )
    except prometheus.PrometheusError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Prometheus metrics are unavailable"
        ) from exc
    rates = {
        "in_bits_per_second": _values_by_label(in_rate, "interface"),
        "out_bits_per_second": _values_by_label(out_rate, "interface"),
        "in_utilization_percent": _values_by_label(in_util, "interface"),
        "out_utilization_percent": _values_by_label(out_util, "interface"),
    }
    return [
        InterfaceSummaryRead(
            interface_id=row.id,
            interface_name=row.name,
            current_in_bits_per_second=rates["in_bits_per_second"].get(row.name),
            current_out_bits_per_second=rates["out_bits_per_second"].get(
                row.name
            ),
            in_utilization_percent=rates["in_utilization_percent"].get(row.name),
            out_utilization_percent=rates["out_utilization_percent"].get(
                row.name
            ),
        )
        for row in rows
    ]


@router.patch(
    "/devices/{device_id}/interfaces/{interface_id}",
    response_model=NetworkInterfaceRead,
    dependencies=[Depends(require_operator)],
)
async def update_device_interface(
    device_id: UUID,
    interface_id: int,
    payload: LinkSpeedOverrideUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_authenticated)],
) -> NetworkInterfaceRead:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    row = await session.scalar(
        select(NetworkInterface).where(
            NetworkInterface.id == interface_id,
            NetworkInterface.device_id == device.id,
        )
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "interface not found")
    row.speed_override_bps = payload.speed_override_bps
    record_audit(
        session,
        principal,
        action="device.interface_speed",
        target_type="device",
        target_id=device.public_id,
        summary=f"Set speed override on {device.name} interface {row.name}",
        details={
            "interface": row.name,
            "speed_override_bps": payload.speed_override_bps,
        },
    )
    await session.commit()
    await session.refresh(row)
    return NetworkInterfaceRead.model_validate(row)


@router.get(
    "/devices/{device_id}/bandwidth",
    response_model=DeviceBandwidth,
    responses={502: {"model": ErrorResponse}},
    dependencies=[Depends(require_viewer)],
)
async def get_device_bandwidth(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    range_hours: Annotated[BandwidthRangeHours, Query()] = BandwidthRangeHours.day,
    step_seconds: Annotated[int, Query(ge=30, le=3600)] = 300,
) -> DeviceBandwidth:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    site = await session.get(Site, device.site_id)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "site not found")
    selector = f"device={json.dumps(device.name)},site={json.dumps(site.code)}"
    in_total = f"sum(interface_in_bits_per_second{{{selector}}})"
    out_total = f"sum(interface_out_bits_per_second{{{selector}}})"
    speed = f"clamp_min(sum(interface_speed_bps{{{selector}}} > 0), 1)"
    expressions = [
        in_total,
        out_total,
        f"100 * {in_total} / {speed}",
        f"100 * {out_total} / {speed}",
    ]
    end = datetime.now(UTC)
    start = end - timedelta(hours=range_hours)
    try:
        values, summary = await asyncio.gather(
            asyncio.gather(
                *(
                    prometheus.query_range(
                        expression,
                        start=start,
                        end=end,
                        step_seconds=step_seconds,
                    )
                    for expression in expressions
                )
            ),
            _device_bandwidth_summary(selector, range_hours),
        )
    except prometheus.PrometheusError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Prometheus metrics are unavailable"
        ) from exc
    return DeviceBandwidth(
        device_id=device.public_id,
        range_seconds=range_hours * 3600,
        step_seconds=step_seconds,
        summary=summary,
        in_bits_per_second=_range_points(values[0]),
        out_bits_per_second=_range_points(values[1]),
        in_utilization_percent=_range_points(values[2]),
        out_utilization_percent=_range_points(values[3]),
    )


@router.get(
    "/devices/{device_id}/interfaces/{interface_id}/metrics",
    response_model=InterfaceMetrics,
    responses={502: {"model": ErrorResponse}},
    dependencies=[Depends(require_viewer)],
)
async def get_device_interface_metrics(
    device_id: UUID,
    interface_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    range_hours: Annotated[BandwidthRangeHours, Query()] = BandwidthRangeHours.day,
    step_seconds: Annotated[int, Query(ge=30, le=3600)] = 300,
) -> InterfaceMetrics:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    row = await session.scalar(
        select(NetworkInterface).where(
            NetworkInterface.id == interface_id,
            NetworkInterface.device_id == device.id,
        )
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "interface not found")
    site = await session.get(Site, device.site_id)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "site not found")
    selector = (
        f"device={json.dumps(device.name)},"
        f"interface={json.dumps(row.name)},"
        f"site={json.dumps(site.code)}"
    )
    rate_window = max(device.poll_interval_seconds * 2, 300)
    queries = {
        "in_bits_per_second": f"interface_in_bits_per_second{{{selector}}}",
        "out_bits_per_second": f"interface_out_bits_per_second{{{selector}}}",
        "in_errors_per_second": (
            f"rate(interface_in_errors_total{{{selector}}}[{rate_window}s])"
        ),
        "out_errors_per_second": (
            f"rate(interface_out_errors_total{{{selector}}}[{rate_window}s])"
        ),
        "crc_errors_per_second": (
            f"rate(interface_in_crc_errors_total{{{selector}}}[{rate_window}s])"
        ),
        "in_discards_per_second": (
            f"rate(interface_in_discards_total{{{selector}}}[{rate_window}s])"
        ),
        "out_discards_per_second": (
            f"rate(interface_out_discards_total{{{selector}}}[{rate_window}s])"
        ),
        "in_utilization_percent": (
            f"interface_in_utilization_ratio{{{selector}}} * 100"
        ),
        "out_utilization_percent": (
            f"interface_out_utilization_ratio{{{selector}}} * 100"
        ),
    }
    end = datetime.now(UTC)
    start = end - timedelta(hours=range_hours)
    try:
        values, summary = await asyncio.gather(
            asyncio.gather(
                *(
                    prometheus.query_range(
                        query, start=start, end=end, step_seconds=step_seconds
                    )
                    for query in queries.values()
                )
            ),
            _link_bandwidth_summary(selector, range_hours),
        )
    except prometheus.PrometheusError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Prometheus metrics are unavailable"
        ) from exc
    result = {
        key: _range_points(series) for key, series in zip(queries, values, strict=True)
    }
    return InterfaceMetrics(
        interface_id=row.id,
        interface_name=row.name,
        range_seconds=range_hours * 3600,
        step_seconds=step_seconds,
        summary=summary,
        **result,
    )


def _vector_values(result: list[dict[str, Any]]) -> dict[str, float]:
    values: dict[str, float] = {}
    for series in result:
        metric = series.get("metric")
        sample = series.get("value")
        if not isinstance(metric, dict) or not isinstance(sample, list):
            continue
        device_id = metric.get("device_id")
        if not isinstance(device_id, str) or len(sample) < 2:
            continue
        try:
            value = float(sample[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            values[device_id] = value
    return values


def _first_value(result: list[dict[str, Any]]) -> float | None:
    return _instant_sample(result)[0]


def _instant_sample(
    result: list[dict[str, Any]], *, multiplier: float = 1.0
) -> tuple[float | None, float | None]:
    for series in result:
        sample = series.get("value")
        if not isinstance(sample, list) or len(sample) < 2:
            continue
        try:
            timestamp = float(sample[0])
            value = float(sample[1]) * multiplier
        except (TypeError, ValueError):
            continue
        if math.isfinite(timestamp) and math.isfinite(value):
            return value, timestamp
    return None, None


def _values_by_label(
    result: list[dict[str, Any]], label: str
) -> dict[str, float]:
    values: dict[str, float] = {}
    for series in result:
        metric = series.get("metric")
        sample = series.get("value")
        if not isinstance(metric, dict) or not isinstance(sample, list):
            continue
        name = metric.get(label)
        if not isinstance(name, str) or len(sample) < 2:
            continue
        try:
            value = float(sample[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            values[name] = value
    return values


async def _link_bandwidth_summary(
    selector: str, range_hours: int
) -> BandwidthSummary:
    window = f"{range_hours}h"
    in_now, out_now, in_util, out_util, peak_in, peak_out = await asyncio.gather(
        prometheus.query(f"interface_in_bits_per_second{{{selector}}}"),
        prometheus.query(f"interface_out_bits_per_second{{{selector}}}"),
        prometheus.query(
            f"interface_in_utilization_ratio{{{selector}}} * 100"
        ),
        prometheus.query(
            f"interface_out_utilization_ratio{{{selector}}} * 100"
        ),
        prometheus.query(
            f"max_over_time(interface_in_bits_per_second{{{selector}}}[{window}])"
        ),
        prometheus.query(
            f"max_over_time(interface_out_bits_per_second{{{selector}}}[{window}])"
        ),
    )
    return BandwidthSummary(
        current_in_bits_per_second=_first_value(in_now),
        current_out_bits_per_second=_first_value(out_now),
        peak_in_bits_per_second=_first_value(peak_in),
        peak_out_bits_per_second=_first_value(peak_out),
        current_in_utilization_percent=_first_value(in_util),
        current_out_utilization_percent=_first_value(out_util),
    )


async def _device_bandwidth_summary(
    selector: str, range_hours: int
) -> BandwidthSummary:
    window = f"{range_hours}h"
    in_total = f"sum(interface_in_bits_per_second{{{selector}}})"
    out_total = f"sum(interface_out_bits_per_second{{{selector}}})"
    speed = f"clamp_min(sum(interface_speed_bps{{{selector}}} > 0), 1)"
    in_util = f"100 * {in_total} / {speed}"
    out_util = f"100 * {out_total} / {speed}"
    in_now, out_now, util_in, util_out, peak_in, peak_out = await asyncio.gather(
        prometheus.query(in_total),
        prometheus.query(out_total),
        prometheus.query(in_util),
        prometheus.query(out_util),
        prometheus.query(f"max_over_time(({in_total})[{window}:5m])"),
        prometheus.query(f"max_over_time(({out_total})[{window}:5m])"),
    )
    return BandwidthSummary(
        current_in_bits_per_second=_first_value(in_now),
        current_out_bits_per_second=_first_value(out_now),
        peak_in_bits_per_second=_first_value(peak_in),
        peak_out_bits_per_second=_first_value(peak_out),
        current_in_utilization_percent=_first_value(util_in),
        current_out_utilization_percent=_first_value(util_out),
    )


async def _device_status(device: Device) -> DeviceV1Status:
    if prometheus.metrics_unavailable():
        return _last_seen_device_status(device)

    selector = f"device_id={json.dumps(str(device.public_id))}"
    up, latency, loss = await asyncio.gather(
        prometheus.query(f"device_up{{{selector}}}"),
        prometheus.query(f"device_latency_ms{{{selector}}}"),
        prometheus.query(f"packet_loss_percent{{{selector}}}"),
    )
    up_value = _first_value(up)
    return DeviceV1Status(
        device_id=device.public_id,
        name=device.name,
        up=None if up_value is None else up_value >= 1,
        latency_ms=_first_value(latency),
        packet_loss_percent=_first_value(loss),
        last_seen_at=device.last_seen_at,
    )


def _last_seen_device_up(device: Device) -> bool:
    if not device.is_active or device.last_seen_at is None:
        return False
    last_seen = device.last_seen_at
    if last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=UTC)
    checks_per_poll = (
        device.ping_count if device.check_type is DeviceCheckType.PING_ONLY else 1
    )
    grace_seconds = (
        2 * device.poll_interval_seconds
        + checks_per_poll * device.ping_timeout_seconds
    )
    return last_seen >= datetime.now(UTC) - timedelta(seconds=grace_seconds)


def _last_seen_device_status(device: Device) -> DeviceV1Status:
    return DeviceV1Status(
        device_id=device.public_id,
        name=device.name,
        up=_last_seen_device_up(device),
        latency_ms=None,
        packet_loss_percent=None,
        last_seen_at=device.last_seen_at,
    )


def _range_points(
    result: list[dict[str, Any]], *, multiplier: float = 1.0
) -> list[MetricPoint]:
    points: list[MetricPoint] = []
    for series in result:
        samples = series.get("values")
        if not isinstance(samples, list):
            continue
        for sample in samples:
            if not isinstance(sample, list) or len(sample) < 2:
                continue
            try:
                timestamp = float(sample[0])
                value = float(sample[1]) * multiplier
            except (TypeError, ValueError):
                continue
            if math.isfinite(timestamp) and math.isfinite(value):
                points.append(MetricPoint(t=timestamp, value=value))
    points.sort(key=lambda point: point.t)
    return points


@router.get(
    "/devices/{device_id}/metrics",
    response_model=DeviceMetricSeries,
    responses={502: {"model": ErrorResponse}},
    dependencies=[Depends(require_viewer)],
)
async def get_device_metrics(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    range_minutes: int = Query(default=60, ge=5, le=1440),
    step_seconds: int = Query(default=30, ge=5, le=3600),
) -> DeviceMetricSeries:
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    end = datetime.now(UTC)
    start = end - timedelta(minutes=range_minutes)
    selector = f"device_id={json.dumps(str(device.public_id))}"
    try:
        latency, packet_loss = await asyncio.gather(
            prometheus.query_range(
                f"ping_latency_seconds{{{selector}}}",
                start=start,
                end=end,
                step_seconds=step_seconds,
            ),
            prometheus.query_range(
                f"packet_loss_percent{{{selector}}}",
                start=start,
                end=end,
                step_seconds=step_seconds,
            ),
        )
    except prometheus.PrometheusError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Prometheus metrics are unavailable"
        ) from exc
    return DeviceMetricSeries(
        device_id=device.public_id,
        latency=_range_points(latency, multiplier=1000),
        packet_loss_percent=_range_points(packet_loss),
    )


@router.get(
    "/devices/{device_id}/metrics/{metric_key}",
    response_model=DeviceMetricResponse,
    responses={502: {"model": ErrorResponse}},
    dependencies=[Depends(require_viewer)],
)
async def get_device_metric(
    device_id: UUID,
    metric_key: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    range_hours: Annotated[BandwidthRangeHours, Query()] = BandwidthRangeHours.day,
) -> DeviceMetricResponse:
    """Generic endpoint for a single device metric time series."""
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    site = await session.get(Site, device.site_id)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "site not found")

    # Define metric configurations
    metric_configs: dict[str, dict[str, Any]] = {
        "availability": {
            "unit": "",
            "expression": f'device_up{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}',
            "step_map": {1: 30, 24: 300, 168: 1800, 720: 3600},
            "multiplier": 1.0,
            "post_process": "availability",
        },
        "cpu": {
            "unit": "%",
            "expression": f'device_cpu_usage_percent{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}',
            "step_map": {1: 30, 24: 300, 168: 1800, 720: 3600},
            "multiplier": 1.0,
        },
        "memory": {
            "unit": "%",
            "expression": f"100 * device_memory_used_bytes{{device={json.dumps(device.name)},site={json.dumps(site.code)}}} / clamp_min(device_memory_total_bytes{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}, 1)",
            "step_map": {1: 30, 24: 300, 168: 1800, 720: 3600},
            "multiplier": 1.0,
        },
        "bandwidth": {
            "unit": "Mbps",
            "expression_in": f'sum(rate(interface_in_octets_total{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}[5m])) * 8',
            "expression_out": f'sum(rate(interface_out_octets_total{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}[5m])) * 8',
            "step_map": {1: 30, 24: 300, 168: 1800, 720: 3600},
            "multiplier": 1.0 / 1_000_000,
            "post_process": "bandwidth",
        },
        "utilization": {
            "unit": "%",
            "expression_in": f'sum(interface_in_utilization_ratio{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}) * 100',
            "expression_out": f'sum(interface_out_utilization_ratio{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}) * 100',
            "step_map": {1: 30, 24: 300, 168: 1800, 720: 3600},
            "multiplier": 1.0,
            "post_process": "utilization",
        },
        "latency": {
            "unit": "ms",
            "expression": f'ping_latency_seconds{{device={json.dumps(device.name)},site={json.dumps(site.code)}}} * 1000',
            "step_map": {1: 30, 24: 300, 168: 1800, 720: 3600},
            "multiplier": 1.0,
            "post_process": "latency",
        },
        "errors_discards": {
            "unit": "count",
            "expression_errors": f'increase(interface_in_errors_total{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}[5m]) + increase(interface_out_errors_total{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}[5m])',
            "expression_discards": f'increase(interface_in_discards_total{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}[5m]) + increase(interface_out_discards_total{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}[5m])',
            "step_map": {1: 30, 24: 300, 168: 1800, 720: 3600},
            "multiplier": 1.0,
            "post_process": "errors_discards",
        },
    }

    if metric_key not in metric_configs:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Unknown metric: {metric_key}. Available: {', '.join(metric_configs.keys())}",
        )

    config = metric_configs[metric_key]
    step_seconds = config["step_map"].get(range_hours, 300)

    end = datetime.now(UTC)
    start = end - timedelta(hours=range_hours)
    stale = False
    observed_at: datetime | None = None

    try:
        if metric_key == "availability":
            # Query device_up and also get latency to determine gaps
            up_result, latency_result = await asyncio.gather(
                prometheus.query_range(
                    config["expression"], start=start, end=end, step_seconds=step_seconds
                ),
                prometheus.query_range(
                    f'ping_latency_seconds{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}',
                    start=start,
                    end=end,
                    step_seconds=step_seconds,
                ),
            )
            points = _range_points(up_result, multiplier=1.0)
            # Add null for gaps where device is down (no latency data)
            latency_points = _range_points(latency_result, multiplier=1000)
            latency_by_time = {p.t: p.value for p in latency_points}
            for point in points:
                if point.value == 0 and point.t not in latency_by_time:
                    # Device was down - keep as 0 but could mark as gap
                    pass
            current = points[-1].value if points else None

        elif metric_key == "bandwidth":
            in_result, out_result = await asyncio.gather(
                prometheus.query_range(
                    config["expression_in"], start=start, end=end, step_seconds=step_seconds
                ),
                prometheus.query_range(
                    config["expression_out"], start=start, end=end, step_seconds=step_seconds
                ),
            )
            in_points = _range_points(in_result, multiplier=config["multiplier"])
            out_points = _range_points(out_result, multiplier=config["multiplier"])
            # Merge in/out points by timestamp
            all_times = {p.t for p in in_points} | {p.t for p in out_points}
            points = []
            for t in sorted(all_times):
                in_val = next((p.value for p in in_points if p.t == t), None)
                out_val = next((p.value for p in out_points if p.t == t), None)
                # For dual-line chart, we return both series as separate points with a marker
                # But the response model expects single series, so we'll return combined for now
                # The frontend will handle dual-line by fetching both
                if in_val is not None or out_val is not None:
                    # Return as combined value for display, frontend can request separately if needed
                    points.append(MetricPoint(t=t, value=in_val if in_val is not None else out_val))
            current = points[-1].value if points else None

        elif metric_key == "utilization":
            in_result, out_result = await asyncio.gather(
                prometheus.query_range(
                    config["expression_in"], start=start, end=end, step_seconds=step_seconds
                ),
                prometheus.query_range(
                    config["expression_out"], start=start, end=end, step_seconds=step_seconds
                ),
            )
            in_points = _range_points(in_result, multiplier=config["multiplier"])
            out_points = _range_points(out_result, multiplier=config["multiplier"])
            all_times = {p.t for p in in_points} | {p.t for p in out_points}
            points = []
            for t in sorted(all_times):
                in_val = next((p.value for p in in_points if p.t == t), None)
                out_val = next((p.value for p in out_points if p.t == t), None)
                # Return peak of in/out
                vals = [v for v in [in_val, out_val] if v is not None]
                if vals:
                    points.append(MetricPoint(t=t, value=max(vals)))
            current = points[-1].value if points else None

        elif metric_key == "latency":
            # Get both latency and uptime to create gaps when device is down
            latency_result, up_result = await asyncio.gather(
                prometheus.query_range(
                    config["expression"], start=start, end=end, step_seconds=step_seconds
                ),
                prometheus.query_range(
                    f'device_up{{device={json.dumps(device.name)},site={json.dumps(site.code)}}}',
                    start=start,
                    end=end,
                    step_seconds=step_seconds,
                ),
            )
            latency_points = _range_points(latency_result, multiplier=config["multiplier"])
            up_points = _range_points(up_result, multiplier=1.0)
            up_by_time = {p.t: p.value for p in up_points}
            points = []
            for p in latency_points:
                if p.t in up_by_time and up_by_time[p.t] == 0:
                    # Device was down - mark as gap (null value)
                    points.append(MetricPoint(t=p.t, value=None))
                else:
                    points.append(p)
            current = points[-1].value if points else None

        elif metric_key == "errors_discards":
            errors_result, discards_result = await asyncio.gather(
                prometheus.query_range(
                    config["expression_errors"], start=start, end=end, step_seconds=step_seconds
                ),
                prometheus.query_range(
                    config["expression_discards"], start=start, end=end, step_seconds=step_seconds
                ),
            )
            errors_points = _range_points(errors_result, multiplier=config["multiplier"])
            discards_points = _range_points(discards_result, multiplier=config["multiplier"])
            all_times = {p.t for p in errors_points} | {p.t for p in discards_points}
            points = []
            for t in sorted(all_times):
                err_val = next((p.value for p in errors_points if p.t == t), None)
                dis_val = next((p.value for p in discards_points if p.t == t), None)
                # Return errors as primary, discards could be separate
                val = err_val if err_val is not None else dis_val
                if val is not None:
                    points.append(MetricPoint(t=t, value=val))
            current = points[-1].value if points else None

        else:
            # cpu, memory
            result, current_result = await asyncio.gather(
                prometheus.query_range(
                    config["expression"], start=start, end=end, step_seconds=step_seconds
                ),
                prometheus.query(config["expression"]),
            )
            points = _range_points(result, multiplier=config["multiplier"])
            current, observed_timestamp = _instant_sample(
                current_result, multiplier=config["multiplier"]
            )
            if current is None:
                current = points[-1].value if points else None
            if observed_timestamp is not None:
                observed_at = datetime.fromtimestamp(observed_timestamp, UTC)
                stale = (end - observed_at).total_seconds() > 45

    except prometheus.PrometheusError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Prometheus metrics are unavailable"
        ) from exc

    return DeviceMetricResponse(
        metric_key=metric_key,
        unit=config["unit"],
        step_seconds=step_seconds,
        range_seconds=range_hours * 3600,
        current=current,
        points=points,
        observed_at=observed_at,
        stale=stale,
    )


@router.get(
    "/devices/{device_id}/health",
    response_model=DeviceHealthSeries,
    responses={502: {"model": ErrorResponse}},
    dependencies=[Depends(require_viewer)],
)
async def get_device_health(
    device_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    range_hours: Annotated[BandwidthRangeHours, Query()] = BandwidthRangeHours.day,
    step_seconds: Annotated[int, Query(ge=30, le=3600)] = 300,
) -> DeviceHealthSeries:
    """CPU, memory and temperature history from the SNMP health gauges."""
    device = await _get_device(session, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "device not found")
    site = await session.get(Site, device.site_id)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "site not found")
    selector = f"device={json.dumps(device.name)},site={json.dumps(site.code)}"
    memory_used = f"device_memory_used_bytes{{{selector}}}"
    memory_total = f"clamp_min(device_memory_total_bytes{{{selector}}}, 1)"
    expressions = [
        f"device_cpu_usage_percent{{{selector}}}",
        f"100 * {memory_used} / {memory_total}",
        f"device_temperature_celsius{{{selector}}}",
    ]
    end = datetime.now(UTC)
    start = end - timedelta(hours=range_hours)
    try:
        values = await asyncio.gather(
            *(
                prometheus.query_range(
                    expression,
                    start=start,
                    end=end,
                    step_seconds=step_seconds,
                )
                for expression in expressions
            )
        )
    except prometheus.PrometheusError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Prometheus metrics are unavailable"
        ) from exc
    return DeviceHealthSeries(
        device_id=device.public_id,
        range_seconds=range_hours * 3600,
        step_seconds=step_seconds,
        cpu_usage_percent=_range_points(values[0]),
        memory_utilization_percent=_range_points(values[1]),
        temperature_celsius=_range_points(values[2]),
    )
