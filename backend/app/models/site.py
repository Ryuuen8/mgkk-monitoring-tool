from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.db.types import BIGINT_PK

if TYPE_CHECKING:
    from app.models.device import Device


class Site(TimestampMixin, Base):
    __tablename__ = "sites"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    # Stable public identity used by the versioned API.
    public_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        default=uuid4,
        unique=True,
        nullable=False,
    )
    # Short, stable identifier; used as the `site` Prometheus label.
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str] = mapped_column(
        String(64), default="UTC", server_default="UTC"
    )
    notes: Mapped[str | None] = mapped_column(Text)

    # passive_deletes: let the database enforce ON DELETE RESTRICT instead of
    # the ORM trying to null out device.site_id.
    devices: Mapped[list["Device"]] = relationship(
        back_populates="site", passive_deletes=True
    )
