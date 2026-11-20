"""Discovery scan configuration, runs, and the review queue.

Candidate identity fields are stored here and never become Prometheus labels.
A candidate is only turned into a monitored device after an operator reviews it.
"""

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CIDR, INET, MACADDR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.credentials import CredentialProfile
    from app.models.device import Device
    from app.models.site import Site

DISCOVERY_RUN_STATUSES = (
    "queued",
    "running",
    "completed",
    "failed",
    "cancelled",
)
DISCOVERY_CANDIDATE_STATES = (
    "pending",
    "needs_profile",
    "approved",
    "ignored",
    "duplicate",
)


class DiscoverySubnet(TimestampMixin, Base):
    __tablename__ = "discovery_subnets"
    __table_args__ = (
        UniqueConstraint("site_id", "cidr", name="uq_discovery_subnets_site_cidr"),
        CheckConstraint(
            "scan_interval_seconds >= 60 AND scan_interval_seconds <= 604800",
            name="valid_scan_interval",
        ),
        CheckConstraint(
            "ping_rate_pps >= 1 AND ping_rate_pps <= 1000",
            name="valid_ping_rate",
        ),
        CheckConstraint(
            "snmp_rate_pps >= 1 AND snmp_rate_pps <= 1000",
            name="valid_snmp_rate",
        ),
        CheckConstraint(
            "ping_timeout_ms >= 100 AND ping_timeout_ms <= 30000",
            name="valid_ping_timeout",
        ),
        CheckConstraint(
            "snmp_timeout_seconds >= 0.2 AND snmp_timeout_seconds <= 30",
            name="valid_snmp_timeout",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        default=uuid4,
        server_default=text("gen_random_uuid()"),
        unique=True,
        nullable=False,
    )
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    cidr: Mapped[str] = mapped_column(CIDR)
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    scan_interval_seconds: Mapped[int] = mapped_column(
        Integer, default=3600, server_default=text("3600")
    )
    ping_rate_pps: Mapped[int] = mapped_column(
        Integer, default=50, server_default=text("50")
    )
    snmp_rate_pps: Mapped[int] = mapped_column(
        Integer, default=10, server_default=text("10")
    )
    ping_timeout_ms: Mapped[int] = mapped_column(
        Integer, default=1000, server_default=text("1000")
    )
    snmp_timeout_seconds: Mapped[float] = mapped_column(
        Float, default=2.0, server_default=text("2.0")
    )
    created_by: Mapped[str | None] = mapped_column(String(120))

    site: Mapped["Site"] = relationship()
    credentials: Mapped[list["DiscoverySubnetCredential"]] = relationship(
        back_populates="subnet",
        cascade="all, delete-orphan",
        order_by="DiscoverySubnetCredential.priority",
    )


class DiscoverySubnetCredential(Base):
    __tablename__ = "discovery_subnet_credentials"
    __table_args__ = (
        UniqueConstraint(
            "subnet_id",
            "credential_profile_id",
            name="uq_discovery_subnet_credentials_pair",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    subnet_id: Mapped[int] = mapped_column(
        ForeignKey("discovery_subnets.id", ondelete="CASCADE"), index=True
    )
    credential_profile_id: Mapped[int] = mapped_column(
        ForeignKey("credential_profiles.id", ondelete="CASCADE"), index=True
    )
    priority: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))

    subnet: Mapped["DiscoverySubnet"] = relationship(back_populates="credentials")
    credential_profile: Mapped["CredentialProfile"] = relationship()


class DiscoveryRun(TimestampMixin, Base):
    __tablename__ = "discovery_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ("
            + ", ".join(f"'{value}'" for value in DISCOVERY_RUN_STATUSES)
            + ")",
            name="valid_status",
        ),
        CheckConstraint("total_hosts >= 0", name="valid_total_hosts"),
        CheckConstraint("responsive_hosts >= 0", name="valid_responsive_hosts"),
        CheckConstraint("snmp_hosts >= 0", name="valid_snmp_hosts"),
        CheckConstraint("candidate_count >= 0", name="valid_candidate_count"),
        Index(
            "uq_discovery_runs_active_subnet",
            "subnet_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        default=uuid4,
        server_default=text("gen_random_uuid()"),
        unique=True,
        nullable=False,
    )
    subnet_id: Mapped[int | None] = mapped_column(
        ForeignKey("discovery_subnets.id", ondelete="SET NULL"), index=True
    )
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    cidr: Mapped[str] = mapped_column(CIDR)
    status: Mapped[str] = mapped_column(
        String(16), default="queued", server_default="queued", index=True
    )
    requested_by: Mapped[str | None] = mapped_column(String(120))
    total_hosts: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    responsive_hosts: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    snmp_hosts: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    candidate_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    subnet: Mapped["DiscoverySubnet | None"] = relationship()
    candidates: Mapped[list["DiscoveryCandidate"]] = relationship(
        back_populates="last_run",
        foreign_keys="DiscoveryCandidate.last_run_id",
    )


class DiscoveryCandidate(TimestampMixin, Base):
    __tablename__ = "discovery_candidates"
    __table_args__ = (
        UniqueConstraint(
            "site_id", "ip_address", name="uq_discovery_candidates_site_ip"
        ),
        Index(
            "uq_discovery_candidates_site_mac",
            "site_id",
            "mac",
            unique=True,
            postgresql_where=text("mac IS NOT NULL"),
        ),
        CheckConstraint(
            "state IN ("
            + ", ".join(f"'{value}'" for value in DISCOVERY_CANDIDATE_STATES)
            + ")",
            name="valid_state",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        default=uuid4,
        server_default=text("gen_random_uuid()"),
        unique=True,
        nullable=False,
    )
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    ip_address: Mapped[str] = mapped_column(INET)
    mac: Mapped[str | None] = mapped_column(MACADDR)
    sys_name: Mapped[str | None] = mapped_column(String(255))
    sys_descr: Mapped[str | None] = mapped_column(Text)
    sys_object_id: Mapped[str | None] = mapped_column(String(255))
    vendor: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(120))
    serial_number: Mapped[str | None] = mapped_column(String(120))
    os_family: Mapped[str | None] = mapped_column(String(32))
    os_version: Mapped[str | None] = mapped_column(String(64))
    device_type: Mapped[str | None] = mapped_column(String(32))
    detected_profile: Mapped[str | None] = mapped_column(String(64))
    profile_matched: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    credential_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("credential_profiles.id", ondelete="SET NULL"), index=True
    )
    state: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending", index=True
    )
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL"), index=True
    )
    last_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("discovery_runs.id", ondelete="SET NULL"), index=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(120))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)

    site: Mapped["Site"] = relationship()
    credential_profile: Mapped["CredentialProfile | None"] = relationship()
    device: Mapped["Device | None"] = relationship()
    last_run: Mapped["DiscoveryRun | None"] = relationship(
        back_populates="candidates", foreign_keys=[last_run_id]
    )


def candidate_identity(candidate: DiscoveryCandidate) -> dict[str, Any]:
    """Non-secret identity fields used by the review UI and audit log."""
    return {
        "ip_address": str(candidate.ip_address),
        "mac_address": candidate.mac,
        "sys_name": candidate.sys_name,
        "vendor": candidate.vendor,
        "model": candidate.model,
        "detected_profile": candidate.detected_profile,
    }
