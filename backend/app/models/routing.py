"""Routing table snapshots and OSPF/BGP adjacency state.

Prefixes, next hops and neighbour identifiers live in PostgreSQL only: the
worker exports per-device aggregate counts, never route or neighbour labels.
"""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BIGINT_PK

ROUTING_NEIGHBOR_PROTOCOLS = ("ospf", "bgp")


class RoutingSnapshot(Base):
    __tablename__ = "routing_snapshots"
    __table_args__ = (
        CheckConstraint("route_count >= 0", name="valid_route_count"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    route_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    # The current 0.0.0.0/0 gateway, kept so a change can be detected.
    default_gateway: Mapped[str | None] = mapped_column(String(64))
    default_interface: Mapped[str | None] = mapped_column(String(128))


class RoutingRoute(Base):
    __tablename__ = "routing_routes"
    __table_args__ = (
        CheckConstraint(
            "prefix_length >= 0 AND prefix_length <= 128", name="valid_prefix"
        ),
        CheckConstraint("metric IS NULL OR metric >= 0", name="valid_metric"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("routing_snapshots.id", ondelete="CASCADE"), index=True
    )
    destination: Mapped[str] = mapped_column(String(64))
    prefix_length: Mapped[int] = mapped_column(Integer)
    next_hop: Mapped[str | None] = mapped_column(String(64))
    out_interface: Mapped[str | None] = mapped_column(String(128))
    protocol: Mapped[str] = mapped_column(String(16))
    metric: Mapped[int | None] = mapped_column(Integer)
    is_default: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )


class RoutingNeighbor(Base):
    __tablename__ = "routing_neighbors"
    __table_args__ = (
        UniqueConstraint(
            "device_id",
            "protocol",
            "neighbor_id",
            name="uq_routing_neighbors_device_protocol_neighbor",
        ),
        CheckConstraint(
            "protocol IN ('ospf', 'bgp')", name="valid_routing_neighbor_protocol"
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    protocol: Mapped[str] = mapped_column(String(8))
    neighbor_id: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(32))
    state_code: Mapped[int | None] = mapped_column(Integer)
    area: Mapped[str | None] = mapped_column(String(64))
    remote_as: Mapped[int | None] = mapped_column(Integer)
    up: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
