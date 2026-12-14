"""VLANs, port membership, MAC tables and spanning tree.

VLAN IDs, MAC addresses and port lists never become metric labels: they are
stored in PostgreSQL and only per-device aggregates are exported.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import BIGINT_PK


class Vlan(Base):
    __tablename__ = "layer2_vlans"
    __table_args__ = (
        UniqueConstraint(
            "device_id", "vlan_id", name="uq_layer2_vlans_device_vlan"
        ),
        CheckConstraint(
            "vlan_id >= 1 AND vlan_id <= 4094", name="valid_layer2_vlan_id"
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    vlan_id: Mapped[int] = mapped_column(Integer)
    name: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(
        String(16), default="active", server_default="active"
    )
    source: Mapped[str] = mapped_column(
        String(16), default="snmp", server_default="snmp"
    )


class VlanPort(Base):
    __tablename__ = "layer2_vlan_ports"
    __table_args__ = (
        UniqueConstraint(
            "device_id",
            "interface",
            "vlan_id",
            name="uq_layer2_vlan_ports_device_interface_vlan",
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    interface: Mapped[str] = mapped_column(String(255))
    vlan_id: Mapped[int] = mapped_column(Integer)
    tagged: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )
    pvid: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )


class MacEntry(Base):
    __tablename__ = "mac_entries"
    __table_args__ = (
        UniqueConstraint(
            "device_id", "vlan_id", "mac", name="uq_mac_entries_device_vlan_mac"
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    vlan_id: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    mac: Mapped[str] = mapped_column(String(32))
    interface: Mapped[str | None] = mapped_column(String(255))
    entry_type: Mapped[str] = mapped_column(
        String(16), default="dynamic", server_default="dynamic"
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class StpBridge(Base):
    __tablename__ = "stp_bridges"
    __table_args__ = (
        UniqueConstraint(
            "device_id", "vlan_id", name="uq_stp_bridges_device_vlan"
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    vlan_id: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    bridge_address: Mapped[str | None] = mapped_column(String(32))
    priority: Mapped[int | None] = mapped_column(Integer)
    root_address: Mapped[str | None] = mapped_column(String(32))
    root_port: Mapped[str | None] = mapped_column(String(255))
    is_root: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    topology_changes: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default="0"
    )
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StpPort(Base):
    __tablename__ = "stp_ports"
    __table_args__ = (
        UniqueConstraint(
            "device_id",
            "vlan_id",
            "interface",
            name="uq_stp_ports_device_vlan_interface",
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    vlan_id: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    interface: Mapped[str] = mapped_column(String(255))
    state: Mapped[str] = mapped_column(String(16))
    role: Mapped[str | None] = mapped_column(String(16))
