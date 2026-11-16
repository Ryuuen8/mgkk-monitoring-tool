"""Admin-only audit log queries."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.models.audit import AuditLog
from app.schemas.audit import AuditLogRead
from app.schemas.common import Page
from app.security import require_admin

router = APIRouter(prefix="/api/v1/audit-log", tags=["audit"])


@router.get(
    "",
    response_model=Page[AuditLogRead],
    dependencies=[Depends(require_admin)],
)
async def list_audit_log(
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: str | None = Query(default=None, max_length=120),
    action: str | None = Query(default=None, max_length=64),
    target_type: str | None = Query(default=None, max_length=32),
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[AuditLogRead]:
    filters: list[Any] = []
    if actor:
        filters.append(AuditLog.actor_username == actor)
    if action:
        filters.append(AuditLog.action == action)
    if target_type:
        filters.append(AuditLog.target_type == target_type)
    if since:
        filters.append(AuditLog.created_at >= since)
    if until:
        filters.append(AuditLog.created_at <= until)

    total = (
        await session.scalar(
            select(func.count()).select_from(AuditLog).where(*filters)
        )
        or 0
    )
    rows = await session.scalars(
        select(AuditLog)
        .where(*filters)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page(
        items=[AuditLogRead.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
