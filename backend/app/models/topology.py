"""Canonical topology links and per-device collection state.

Links are derived from the raw adjacencies in ``device_neighbors`` and stored
here so the map never needs to walk devices live.  MACs, interface names, and
neighbour identities stay in PostgreSQL; only aggregate counts may become
Prometheus metrics.
"""

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BIGINT_PK

TOPOLOGY_LINK_STATUSES = ("active", "stale")


class TopologyLink(Base):
    __tablename__ = "topology_links"
    __table_args__ = (
        UniqueConstraint("link_key", name="uq_topology_links_link_key"),
        CheckConstraint(
            "status IN ('active', 'stale')", name="valid_link_status"
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    # The endpoint with the lower (device id, interface) sorts first so both
    # sides of a two-sided report resolve to the same row.
    source_device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    target_device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL"), index=True
    )
    source_interface: Mapped[str | None] = mapped_column(String(255))
    target_interface: Mapped[str | None] = mapped_column(String(255))
    protocol: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(
        String(16), default="active", server_default="active"
    )
    link_key: Mapped[str] = mapped_column(String(512))
    # Remote identity as advertised, kept for unresolved targets.
    target_name: Mapped[str | None] = mapped_column(String(255))
    target_address: Mapped[str | None] = mapped_column(String(64))
    target_platform: Mapped[str | None] = mapped_column(String(255))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DeviceCollectionState(Base):
    __tablename__ = "device_collection_state"
    __table_args__ = (
        UniqueConstraint(
            "device_id", "kind", name="uq_device_collection_state_device_kind"
        ),
        CheckConstraint(
            "status IN ('ok', 'error')", name="valid_collection_status"
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    # e.g. "neighbors", "routing", "layer2".
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(
        String(16), default="ok", server_default="ok"
    )
    last_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    error: Mapped[str | None] = mapped_column(String(500))
