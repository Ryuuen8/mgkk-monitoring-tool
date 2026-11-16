from datetime import datetime
from typing import Any

from app.schemas.common import ORMModel


class AuditLogRead(ORMModel):
    id: int
    created_at: datetime
    actor_username: str
    actor_role: str
    action: str
    target_type: str
    target_id: str | None
    summary: str
    details: dict[str, Any]
