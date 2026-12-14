from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.db.types import BIGINT_PK

if TYPE_CHECKING:
    from app.models.device import Device


class NetworkInterface(TimestampMixin, Base):
    __tablename__ = "network_interfaces"
    __table_args__ = (
        UniqueConstraint("device_id", "if_index", name="uq_interface_device_index"),
        CheckConstraint(
            "speed_override_bps IS NULL OR speed_override_bps > 0",
            name="valid_speed_override",
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    if_index: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(String(255))
    admin_status: Mapped[int | None] = mapped_column(Integer)
    oper_status: Mapped[int | None] = mapped_column(Integer)
    speed_bps: Mapped[int | None] = mapped_column(BigInteger)
    speed_override_bps: Mapped[int | None] = mapped_column(BigInteger)
    last_in_octets: Mapped[Decimal | None] = mapped_column(Numeric(20, 0))
    last_out_octets: Mapped[Decimal | None] = mapped_column(Numeric(20, 0))
    last_in_errors: Mapped[Decimal | None] = mapped_column(Numeric(20, 0))
    last_out_errors: Mapped[Decimal | None] = mapped_column(Numeric(20, 0))
    last_crc_errors: Mapped[Decimal | None] = mapped_column(Numeric(20, 0))
    last_in_discards: Mapped[Decimal | None] = mapped_column(Numeric(20, 0))
    last_out_discards: Mapped[Decimal | None] = mapped_column(Numeric(20, 0))
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    device: Mapped["Device"] = relationship(back_populates="interfaces")
