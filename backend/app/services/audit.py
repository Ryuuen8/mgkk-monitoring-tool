"""Audit entries for mutations, with secret-shaped fields stripped."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog
from app.security import Principal

_SENSITIVE_MARKERS = (
    "secret",
    "password",
    "passphrase",
    "community",
    "token",
    "credential",
    "key",
)


def _safe_details(details: dict[str, Any] | None) -> dict[str, Any]:
    if not details:
        return {}
    return {
        key: value
        for key, value in details.items()
        if not any(marker in key.lower() for marker in _SENSITIVE_MARKERS)
    }


def record_audit(
    session: AsyncSession,
    principal: Principal,
    *,
    action: str,
    target_type: str,
    target_id: str | int | UUID | None = None,
    summary: str,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor_subject=principal.subject,
        actor_username=principal.username,
        actor_role=principal.role.value if principal.role else "",
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        summary=summary[:255],
        details=_safe_details(details),
    )
    session.add(entry)
    return entry
