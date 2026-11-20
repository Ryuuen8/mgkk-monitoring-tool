"""Discovery subnet management, scans, and the candidate review queue."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Select, String, cast, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.session import get_session
from app.models import (
    DISCOVERY_CANDIDATE_STATES,
    DISCOVERY_RUN_STATUSES,
    CollectorType,
    CredentialProfile,
    CredentialType,
    Device,
    DeviceCheckType,
    DeviceType,
    DiscoveryCandidate,
    DiscoveryRun,
    DiscoverySubnet,
    DiscoverySubnetCredential,
    OsFamily,
    Site,
    candidate_identity,
)
from app.profiles.schema import BASELINE_PROFILE
from app.schemas import Page
from app.schemas.discovery import (
    DiscoveryCandidateApprove,
    DiscoveryCandidateIgnore,
    DiscoveryCandidateRead,
    DiscoveryRunRead,
    DiscoverySubnetCreate,
    DiscoverySubnetRead,
    DiscoverySubnetUpdate,
    DiscoverySummary,
)
from app.security import Principal, require_admin, require_operator, require_viewer
from app.services.audit import record_audit

router = APIRouter(prefix="/discovery", tags=["discovery"])

SUBNET_NOT_FOUND = "discovery subnet not found"
RUN_NOT_FOUND = "discovery run not found"
CANDIDATE_NOT_FOUND = "discovery candidate not found"
SUBNET_CIDR_CONFLICT = "a discovery subnet with this CIDR already exists for the site"
ACTIVE_RUN = "a scan for this subnet is already queued or running"
CANDIDATE_LINKED = "candidate is already linked to a device"
DEVICE_CONFLICT = "a device with this name or MAC address already exists"

_SNMP_TYPES = {CredentialType.SNMP_V2C, CredentialType.SNMP_V3}
_SSH_TYPES = {CredentialType.SSH, CredentialType.CISCO_SSH}
_ACTIVE_RUN_STATUSES = {"queued", "running"}
_SUBNET_REQUIRED = (
    "enabled",
    "scan_interval_seconds",
    "ping_rate_pps",
    "snmp_rate_pps",
    "ping_timeout_ms",
    "snmp_timeout_seconds",
)


def _subnet_query() -> Select[DiscoverySubnet]:
    return select(DiscoverySubnet).options(
        selectinload(DiscoverySubnet.site),
        selectinload(DiscoverySubnet.credentials).selectinload(
            DiscoverySubnetCredential.credential_profile
        ),
    )


async def _load_subnet(
    session: AsyncSession, subnet_id: int
) -> DiscoverySubnet | None:
    return await session.scalar(
        _subnet_query().where(DiscoverySubnet.id == subnet_id)
    )


async def _snmp_profiles(
    session: AsyncSession, profile_ids: list[int]
) -> list[CredentialProfile]:
    rows = list(
        await session.scalars(
            select(CredentialProfile).where(CredentialProfile.id.in_(profile_ids))
        )
    )
    by_id = {row.id: row for row in rows}
    missing = [profile_id for profile_id in profile_ids if profile_id not in by_id]
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"credential profiles not found: {missing}",
        )
    wrong = [
        by_id[profile_id].name
        for profile_id in profile_ids
        if by_id[profile_id].credential_type not in _SNMP_TYPES
    ]
    if wrong:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "discovery requires SNMP v2c or v3 credential profiles: "
            + ", ".join(wrong),
        )
    return [by_id[profile_id] for profile_id in profile_ids]


async def _active_run_id(
    session: AsyncSession, subnet_id: int
) -> int | None:
    return await session.scalar(
        select(DiscoveryRun.id)
        .where(
            DiscoveryRun.subnet_id == subnet_id,
            DiscoveryRun.status.in_(_ACTIVE_RUN_STATUSES),
        )
        .limit(1)
    )


def _reject_nulls(changes: dict[str, Any]) -> None:
    nulls = sorted(
        field
        for field in _SUBNET_REQUIRED
        if field in changes and changes[field] is None
    )
    if nulls:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"fields may not be null: {nulls}",
        )


@router.get(
    "/subnets",
    response_model=Page[DiscoverySubnetRead],
    dependencies=[Depends(require_viewer)],
)
async def list_subnets(
    session: Annotated[AsyncSession, Depends(get_session)],
    site_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[DiscoverySubnetRead]:
    filters = []
    if site_id is not None:
        filters.append(DiscoverySubnet.site_id == site_id)
    total = (
        await session.scalar(
            select(func.count()).select_from(DiscoverySubnet).where(*filters)
        )
        or 0
    )
    rows = await session.scalars(
        _subnet_query()
        .where(*filters)
        .order_by(DiscoverySubnet.site_id, DiscoverySubnet.cidr)
        .limit(limit)
        .offset(offset)
    )
    return Page(
        items=[DiscoverySubnetRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/subnets",
    response_model=DiscoverySubnetRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_subnet(
    payload: DiscoverySubnetCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_operator)],
) -> DiscoverySubnetRead:
    if await session.get(Site, payload.site_id) is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "site not found"
        )
    profiles = await _snmp_profiles(session, payload.credential_profile_ids)
    subnet = DiscoverySubnet(
        site_id=payload.site_id,
        cidr=payload.cidr,
        enabled=payload.enabled,
        scan_interval_seconds=payload.scan_interval_seconds,
        ping_rate_pps=payload.ping_rate_pps,
        snmp_rate_pps=payload.snmp_rate_pps,
        ping_timeout_ms=payload.ping_timeout_ms,
        snmp_timeout_seconds=payload.snmp_timeout_seconds,
        created_by=principal.username or principal.subject,
        credentials=[
            DiscoverySubnetCredential(
                credential_profile_id=profile.id, priority=index
            )
            for index, profile in enumerate(profiles)
        ],
    )
    session.add(subnet)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, SUBNET_CIDR_CONFLICT
        ) from None
    record_audit(
        session,
        principal,
        action="discovery.subnet_create",
        target_type="discovery_subnet",
        target_id=subnet.id,
        summary=f"Added discovery subnet {subnet.cidr}",
        details={
            "site_id": subnet.site_id,
            "cidr": str(subnet.cidr),
            "credential_profile_ids": payload.credential_profile_ids,
        },
    )
    await session.commit()
    loaded = await _load_subnet(session, subnet.id)
    if loaded is None:  # pragma: no cover - just committed
        raise HTTPException(status.HTTP_404_NOT_FOUND, SUBNET_NOT_FOUND)
    return DiscoverySubnetRead.model_validate(loaded)


@router.patch(
    "/subnets/{subnet_id}",
    response_model=DiscoverySubnetRead,
    dependencies=[Depends(require_admin)],
)
async def update_subnet(
    subnet_id: int,
    payload: DiscoverySubnetUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_operator)],
) -> DiscoverySubnetRead:
    subnet = await _load_subnet(session, subnet_id)
    if subnet is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, SUBNET_NOT_FOUND)
    changes = payload.model_dump(exclude_unset=True)
    _reject_nulls(changes)
    profile_ids = changes.pop("credential_profile_ids", None)
    if "credential_profile_ids" in payload.model_fields_set and profile_ids is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "credential_profile_ids may not be null",
        )
    if profile_ids is not None:
        profiles = await _snmp_profiles(session, profile_ids)
        subnet.credentials = [
            DiscoverySubnetCredential(
                credential_profile_id=profile.id, priority=index
            )
            for index, profile in enumerate(profiles)
        ]
    for field, value in changes.items():
        setattr(subnet, field, value)
    record_audit(
        session,
        principal,
        action="discovery.subnet_update",
        target_type="discovery_subnet",
        target_id=subnet.id,
        summary=f"Updated discovery subnet {subnet.cidr}",
        details={"fields": sorted(payload.model_fields_set)},
    )
    await session.commit()
    loaded = await _load_subnet(session, subnet.id)
    if loaded is None:  # pragma: no cover - just committed
        raise HTTPException(status.HTTP_404_NOT_FOUND, SUBNET_NOT_FOUND)
    return DiscoverySubnetRead.model_validate(loaded)


@router.delete(
    "/subnets/{subnet_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def delete_subnet(
    subnet_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_operator)],
) -> None:
    subnet = await _load_subnet(session, subnet_id)
    if subnet is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, SUBNET_NOT_FOUND)
    if await _active_run_id(session, subnet_id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, ACTIVE_RUN)
    record_audit(
        session,
        principal,
        action="discovery.subnet_delete",
        target_type="discovery_subnet",
        target_id=subnet.id,
        summary=f"Deleted discovery subnet {subnet.cidr}",
        details={"site_id": subnet.site_id, "cidr": str(subnet.cidr)},
    )
    await session.delete(subnet)
    await session.commit()


@router.post(
    "/subnets/{subnet_id}/scan",
    response_model=DiscoveryRunRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_operator)],
)
async def scan_subnet(
    subnet_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_operator)],
) -> DiscoveryRunRead:
    subnet = await _load_subnet(session, subnet_id)
    if subnet is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, SUBNET_NOT_FOUND)
    if not subnet.credentials:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "subnet has no SNMP credentials",
        )
    if await _active_run_id(session, subnet_id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, ACTIVE_RUN)
    run = DiscoveryRun(
        subnet_id=subnet.id,
        site_id=subnet.site_id,
        cidr=subnet.cidr,
        status="queued",
        requested_by=principal.username or principal.subject,
    )
    session.add(run)
    await session.flush()
    record_audit(
        session,
        principal,
        action="discovery.scan",
        target_type="discovery_run",
        target_id=run.id,
        summary=f"Queued discovery scan for {subnet.cidr}",
        details={"subnet_id": subnet.id, "cidr": str(subnet.cidr)},
    )
    await session.commit()
    await session.refresh(run)
    return DiscoveryRunRead.model_validate(run)


@router.get(
    "/runs",
    response_model=Page[DiscoveryRunRead],
    dependencies=[Depends(require_viewer)],
)
async def list_runs(
    session: Annotated[AsyncSession, Depends(get_session)],
    subnet_id: int | None = Query(default=None),
    run_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[DiscoveryRunRead]:
    filters = []
    if subnet_id is not None:
        filters.append(DiscoveryRun.subnet_id == subnet_id)
    if run_status is not None:
        if run_status not in DISCOVERY_RUN_STATUSES:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid run status"
            )
        filters.append(DiscoveryRun.status == run_status)
    total = (
        await session.scalar(
            select(func.count()).select_from(DiscoveryRun).where(*filters)
        )
        or 0
    )
    rows = await session.scalars(
        select(DiscoveryRun)
        .where(*filters)
        .order_by(DiscoveryRun.created_at.desc(), DiscoveryRun.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page(
        items=[DiscoveryRunRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/runs/{run_id}",
    response_model=DiscoveryRunRead,
    dependencies=[Depends(require_viewer)],
)
async def get_run(
    run_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DiscoveryRunRead:
    run = await session.get(DiscoveryRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, RUN_NOT_FOUND)
    return DiscoveryRunRead.model_validate(run)


@router.post(
    "/runs/{run_id}/cancel",
    response_model=DiscoveryRunRead,
    dependencies=[Depends(require_operator)],
)
async def cancel_run(
    run_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_operator)],
) -> DiscoveryRunRead:
    run = await session.get(DiscoveryRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, RUN_NOT_FOUND)
    if run.status not in _ACTIVE_RUN_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "only queued or running scans can be cancelled"
        )
    run.status = "cancelled"
    run.finished_at = datetime.now(UTC)
    record_audit(
        session,
        principal,
        action="discovery.cancel",
        target_type="discovery_run",
        target_id=run.id,
        summary=f"Cancelled discovery scan {run.id}",
        details={"cidr": str(run.cidr)},
    )
    await session.commit()
    await session.refresh(run)
    return DiscoveryRunRead.model_validate(run)


@router.get(
    "/candidates",
    response_model=Page[DiscoveryCandidateRead],
    dependencies=[Depends(require_viewer)],
)
async def list_candidates(
    session: Annotated[AsyncSession, Depends(get_session)],
    state: str | None = Query(default=None),
    site_id: int | None = Query(default=None),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[DiscoveryCandidateRead]:
    filters = []
    if state is not None:
        if state not in DISCOVERY_CANDIDATE_STATES:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid candidate state"
            )
        filters.append(DiscoveryCandidate.state == state)
    if site_id is not None:
        filters.append(DiscoveryCandidate.site_id == site_id)
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            DiscoveryCandidate.sys_name.ilike(pattern)
            | cast(DiscoveryCandidate.ip_address, String).like(pattern)
            | cast(DiscoveryCandidate.mac, String).like(pattern)
        )
    total = (
        await session.scalar(
            select(func.count()).select_from(DiscoveryCandidate).where(*filters)
        )
        or 0
    )
    rows = await session.scalars(
        select(DiscoveryCandidate)
        .where(*filters)
        .options(
            selectinload(DiscoveryCandidate.site),
            selectinload(DiscoveryCandidate.credential_profile),
        )
        .order_by(DiscoveryCandidate.last_seen_at.desc(), DiscoveryCandidate.id)
        .limit(limit)
        .offset(offset)
    )
    return Page(
        items=[DiscoveryCandidateRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


async def _load_candidate(
    session: AsyncSession, candidate_id: int
) -> DiscoveryCandidate | None:
    return await session.scalar(
        select(DiscoveryCandidate)
        .where(DiscoveryCandidate.id == candidate_id)
        .options(
            selectinload(DiscoveryCandidate.site),
            selectinload(DiscoveryCandidate.credential_profile),
        )
    )


@router.get(
    "/candidates/{candidate_id}",
    response_model=DiscoveryCandidateRead,
    dependencies=[Depends(require_viewer)],
)
async def get_candidate(
    candidate_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DiscoveryCandidateRead:
    candidate = await _load_candidate(session, candidate_id)
    if candidate is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CANDIDATE_NOT_FOUND)
    return DiscoveryCandidateRead.model_validate(candidate)


async def _device_credential(
    session: AsyncSession,
    check_type: DeviceCheckType,
    credential_profile_id: int | None,
) -> CredentialProfile | None:
    if check_type is DeviceCheckType.PING_ONLY:
        if credential_profile_id is not None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "ping-only checks must not have a credential profile",
            )
        return None
    if credential_profile_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "this check type requires a credential profile",
        )
    profile = await session.get(CredentialProfile, credential_profile_id)
    if profile is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "credential profile not found"
        )
    expected = {
        DeviceCheckType.SNMP: _SNMP_TYPES,
        DeviceCheckType.ROUTEROS_API: {CredentialType.ROUTEROS_API},
        DeviceCheckType.RESTCONF: {CredentialType.CISCO_RESTCONF},
    }[check_type]
    if profile.credential_type not in expected:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "credential profile type does not match the device check type",
        )
    return profile


async def _ssh_credential(
    session: AsyncSession, check_type: DeviceCheckType, profile_id: int | None
) -> None:
    if profile_id is None:
        return
    if check_type is not DeviceCheckType.SNMP:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "SSH collection requires an SNMP check type",
        )
    profile = await session.get(CredentialProfile, profile_id)
    if profile is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "SSH credential profile not found",
        )
    if profile.credential_type not in _SSH_TYPES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "SSH collection requires an SSH credential profile",
        )


def _device_type(value: str | None) -> DeviceType:
    try:
        return DeviceType(value) if value else DeviceType.OTHER
    except ValueError:
        return DeviceType.OTHER


def _os_family(value: str | None) -> OsFamily | None:
    try:
        return OsFamily(value) if value else None
    except ValueError:
        return None


@router.post(
    "/candidates/{candidate_id}/approve",
    response_model=DiscoveryCandidateRead,
    dependencies=[Depends(require_operator)],
)
async def approve_candidate(
    candidate_id: int,
    payload: DiscoveryCandidateApprove,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_operator)],
) -> DiscoveryCandidateRead:
    candidate = await _load_candidate(session, candidate_id)
    if candidate is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CANDIDATE_NOT_FOUND)
    if candidate.state == "approved" or candidate.device_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, CANDIDATE_LINKED)

    credential_profile_id = (
        payload.credential_profile_id
        if "credential_profile_id" in payload.model_fields_set
        else candidate.credential_profile_id
    )
    if (
        payload.check_type is DeviceCheckType.PING_ONLY
        and "credential_profile_id" not in payload.model_fields_set
    ):
        credential_profile_id = None
    check_type = payload.check_type or (
        DeviceCheckType.SNMP
        if credential_profile_id is not None
        else DeviceCheckType.PING_ONLY
    )
    await _device_credential(session, check_type, credential_profile_id)
    await _ssh_credential(
        session, check_type, payload.ssh_credential_profile_id
    )
    collector = payload.collector or (
        CollectorType.CISCO
        if (candidate.vendor or "").lower() == "cisco"
        else CollectorType.GENERIC
    )
    if (
        check_type is DeviceCheckType.ROUTEROS_API
        and collector is not CollectorType.MIKROTIK
    ) or (
        check_type is DeviceCheckType.RESTCONF
        and collector is not CollectorType.CISCO
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "collector does not match the device check type",
        )

    profile = payload.profile or (
        candidate.detected_profile if candidate.profile_matched else None
    )
    address = str(candidate.ip_address)
    name = (payload.name or candidate.sys_name or f"host-{address}")[:120]
    device = Device(
        site_id=candidate.site_id,
        name=name,
        hostname=payload.hostname or candidate.sys_name,
        mgmt_ip=address,
        mac=candidate.mac,
        device_type=payload.device_type or _device_type(candidate.device_type),
        check_type=check_type,
        collector=collector,
        credential_profile_id=(
            None if check_type is DeviceCheckType.PING_ONLY else credential_profile_id
        ),
        ssh_credential_profile_id=payload.ssh_credential_profile_id,
        vendor=(candidate.vendor or "").lower() or None,
        model=candidate.model,
        os_family=_os_family(candidate.os_family),
        os_version=candidate.os_version,
        serial_number=candidate.serial_number,
        profile=profile,
        profile_pinned=payload.profile is not None,
        basic_metrics_only=profile in (None, BASELINE_PROFILE),
        poll_interval_seconds=payload.poll_interval_seconds or 60,
        tags=payload.tags,
        notes=payload.notes,
    )
    session.add(device)
    candidate.state = "approved"
    candidate.reviewed_by = principal.username or principal.subject
    candidate.reviewed_at = datetime.now(UTC)
    if payload.note is not None:
        candidate.note = payload.note
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, DEVICE_CONFLICT
        ) from None
    candidate.device_id = device.id
    record_audit(
        session,
        principal,
        action="discovery.approve",
        target_type="discovery_candidate",
        target_id=candidate.id,
        summary=f"Approved discovered device {name}",
        details={
            **candidate_identity(candidate),
            "device_id": device.id,
            "profile": profile,
        },
    )
    await session.commit()
    loaded = await _load_candidate(session, candidate.id)
    if loaded is None:  # pragma: no cover - just committed
        raise HTTPException(status.HTTP_404_NOT_FOUND, CANDIDATE_NOT_FOUND)
    return DiscoveryCandidateRead.model_validate(loaded)


@router.post(
    "/candidates/{candidate_id}/ignore",
    response_model=DiscoveryCandidateRead,
    dependencies=[Depends(require_operator)],
)
async def ignore_candidate(
    candidate_id: int,
    payload: DiscoveryCandidateIgnore,
    session: Annotated[AsyncSession, Depends(get_session)],
    principal: Annotated[Principal, Depends(require_operator)],
) -> DiscoveryCandidateRead:
    candidate = await _load_candidate(session, candidate_id)
    if candidate is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CANDIDATE_NOT_FOUND)
    if candidate.device_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, CANDIDATE_LINKED)
    candidate.state = "ignored"
    candidate.reviewed_by = principal.username or principal.subject
    candidate.reviewed_at = datetime.now(UTC)
    if payload.note is not None:
        candidate.note = payload.note
    record_audit(
        session,
        principal,
        action="discovery.ignore",
        target_type="discovery_candidate",
        target_id=candidate.id,
        summary=f"Ignored discovered device {candidate.ip_address}",
        details=candidate_identity(candidate),
    )
    await session.commit()
    loaded = await _load_candidate(session, candidate.id)
    if loaded is None:  # pragma: no cover - just committed
        raise HTTPException(status.HTTP_404_NOT_FOUND, CANDIDATE_NOT_FOUND)
    return DiscoveryCandidateRead.model_validate(loaded)


@router.get(
    "/summary",
    response_model=DiscoverySummary,
    dependencies=[Depends(require_viewer)],
)
async def get_summary(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DiscoverySummary:
    subnets = (
        await session.scalar(
            select(func.count()).select_from(DiscoverySubnet)
        )
        or 0
    )
    counts = {
        state: 0
        for state in DISCOVERY_CANDIDATE_STATES
    }
    rows = await session.execute(
        select(DiscoveryCandidate.state, func.count()).group_by(
            DiscoveryCandidate.state
        )
    )
    for state, count in rows:
        counts[state] = count
    active_runs = (
        await session.scalar(
            select(func.count())
            .select_from(DiscoveryRun)
            .where(DiscoveryRun.status.in_(_ACTIVE_RUN_STATUSES))
        )
        or 0
    )
    latest_run = await session.scalar(
        select(DiscoveryRun)
        .order_by(DiscoveryRun.created_at.desc(), DiscoveryRun.id.desc())
        .limit(1)
    )
    return DiscoverySummary(
        subnets=subnets,
        pending=counts.get("pending", 0),
        needs_profile=counts.get("needs_profile", 0),
        approved=counts.get("approved", 0),
        ignored=counts.get("ignored", 0),
        duplicate=counts.get("duplicate", 0),
        active_runs=active_runs,
        latest_run=(
            DiscoveryRunRead.model_validate(latest_run)
            if latest_run is not None
            else None
        ),
    )
