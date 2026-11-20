"""Add subnet discovery, scan runs, and the review queue.

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RUN_STATUSES = ("queued", "running", "completed", "failed", "cancelled")
_CANDIDATE_STATES = (
    "pending",
    "needs_profile",
    "approved",
    "ignored",
    "duplicate",
)


def _in_check(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def upgrade() -> None:
    op.create_table(
        "discovery_subnets",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "public_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("site_id", sa.BigInteger(), nullable=False),
        sa.Column("cidr", postgresql.CIDR(), nullable=False),
        sa.Column(
            "enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "scan_interval_seconds",
            sa.Integer(),
            server_default=sa.text("3600"),
            nullable=False,
        ),
        sa.Column(
            "ping_rate_pps", sa.Integer(), server_default=sa.text("50"), nullable=False
        ),
        sa.Column(
            "snmp_rate_pps", sa.Integer(), server_default=sa.text("10"), nullable=False
        ),
        sa.Column(
            "ping_timeout_ms",
            sa.Integer(),
            server_default=sa.text("1000"),
            nullable=False,
        ),
        sa.Column(
            "snmp_timeout_seconds",
            sa.Float(),
            server_default=sa.text("2.0"),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(length=120), nullable=True),
        sa.CheckConstraint(
            "scan_interval_seconds >= 60 AND scan_interval_seconds <= 604800",
            name="ck_discovery_subnets_valid_scan_interval",
        ),
        sa.CheckConstraint(
            "ping_rate_pps >= 1 AND ping_rate_pps <= 1000",
            name="ck_discovery_subnets_valid_ping_rate",
        ),
        sa.CheckConstraint(
            "snmp_rate_pps >= 1 AND snmp_rate_pps <= 1000",
            name="ck_discovery_subnets_valid_snmp_rate",
        ),
        sa.CheckConstraint(
            "ping_timeout_ms >= 100 AND ping_timeout_ms <= 30000",
            name="ck_discovery_subnets_valid_ping_timeout",
        ),
        sa.CheckConstraint(
            "snmp_timeout_seconds >= 0.2 AND snmp_timeout_seconds <= 30",
            name="ck_discovery_subnets_valid_snmp_timeout",
        ),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name="fk_discovery_subnets_site_id_sites"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_discovery_subnets"),
        sa.UniqueConstraint("public_id", name="uq_discovery_subnets_public_id"),
        sa.UniqueConstraint(
            "site_id", "cidr", name="uq_discovery_subnets_site_cidr"
        ),
    )
    op.create_index(
        "ix_discovery_subnets_site_id", "discovery_subnets", ["site_id"]
    )

    op.create_table(
        "discovery_subnet_credentials",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("subnet_id", sa.BigInteger(), nullable=False),
        sa.Column("credential_profile_id", sa.BigInteger(), nullable=False),
        sa.Column("priority", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(
            ["credential_profile_id"],
            ["credential_profiles.id"],
            name="fk_discovery_subnet_credentials_credential_profile_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["subnet_id"],
            ["discovery_subnets.id"],
            name="fk_discovery_subnet_credentials_subnet_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_discovery_subnet_credentials"),
        sa.UniqueConstraint(
            "subnet_id",
            "credential_profile_id",
            name="uq_discovery_subnet_credentials_pair",
        ),
    )
    op.create_index(
        "ix_discovery_subnet_credentials_subnet_id",
        "discovery_subnet_credentials",
        ["subnet_id"],
    )
    op.create_index(
        "ix_discovery_subnet_credentials_credential_profile_id",
        "discovery_subnet_credentials",
        ["credential_profile_id"],
    )

    op.create_table(
        "discovery_runs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "public_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("subnet_id", sa.BigInteger(), nullable=True),
        sa.Column("site_id", sa.BigInteger(), nullable=False),
        sa.Column("cidr", postgresql.CIDR(), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default="queued", nullable=False
        ),
        sa.Column("requested_by", sa.String(length=120), nullable=True),
        sa.Column(
            "total_hosts", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "responsive_hosts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "snmp_hosts", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "candidate_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            _in_check("status", _RUN_STATUSES),
            name="ck_discovery_runs_valid_status",
        ),
        sa.CheckConstraint(
            "total_hosts >= 0", name="ck_discovery_runs_valid_total_hosts"
        ),
        sa.CheckConstraint(
            "responsive_hosts >= 0",
            name="ck_discovery_runs_valid_responsive_hosts",
        ),
        sa.CheckConstraint(
            "snmp_hosts >= 0", name="ck_discovery_runs_valid_snmp_hosts"
        ),
        sa.CheckConstraint(
            "candidate_count >= 0", name="ck_discovery_runs_valid_candidate_count"
        ),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name="fk_discovery_runs_site_id_sites"
        ),
        sa.ForeignKeyConstraint(
            ["subnet_id"],
            ["discovery_subnets.id"],
            name="fk_discovery_runs_subnet_id",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_discovery_runs"),
        sa.UniqueConstraint("public_id", name="uq_discovery_runs_public_id"),
    )
    op.create_index("ix_discovery_runs_subnet_id", "discovery_runs", ["subnet_id"])
    op.create_index("ix_discovery_runs_site_id", "discovery_runs", ["site_id"])
    op.create_index("ix_discovery_runs_status", "discovery_runs", ["status"])
    op.create_index(
        "uq_discovery_runs_active_subnet",
        "discovery_runs",
        ["subnet_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )

    op.create_table(
        "discovery_candidates",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "public_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("site_id", sa.BigInteger(), nullable=False),
        sa.Column("ip_address", postgresql.INET(), nullable=False),
        sa.Column("mac", postgresql.MACADDR(), nullable=True),
        sa.Column("sys_name", sa.String(length=255), nullable=True),
        sa.Column("sys_descr", sa.Text(), nullable=True),
        sa.Column("sys_object_id", sa.String(length=255), nullable=True),
        sa.Column("vendor", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("serial_number", sa.String(length=120), nullable=True),
        sa.Column("os_family", sa.String(length=32), nullable=True),
        sa.Column("os_version", sa.String(length=64), nullable=True),
        sa.Column("device_type", sa.String(length=32), nullable=True),
        sa.Column("detected_profile", sa.String(length=64), nullable=True),
        sa.Column(
            "profile_matched",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("credential_profile_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "state", sa.String(length=20), server_default="pending", nullable=False
        ),
        sa.Column("device_id", sa.BigInteger(), nullable=True),
        sa.Column("last_run_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("reviewed_by", sa.String(length=120), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            _in_check("state", _CANDIDATE_STATES),
            name="ck_discovery_candidates_valid_state",
        ),
        sa.ForeignKeyConstraint(
            ["credential_profile_id"],
            ["credential_profiles.id"],
            name="fk_discovery_candidates_credential_profile_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_discovery_candidates_device_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["last_run_id"],
            ["discovery_runs.id"],
            name="fk_discovery_candidates_last_run_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name="fk_discovery_candidates_site_id_sites"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_discovery_candidates"),
        sa.UniqueConstraint("public_id", name="uq_discovery_candidates_public_id"),
        sa.UniqueConstraint(
            "site_id", "ip_address", name="uq_discovery_candidates_site_ip"
        ),
    )
    op.create_index(
        "ix_discovery_candidates_site_id", "discovery_candidates", ["site_id"]
    )
    op.create_index(
        "ix_discovery_candidates_credential_profile_id",
        "discovery_candidates",
        ["credential_profile_id"],
    )
    op.create_index(
        "ix_discovery_candidates_state", "discovery_candidates", ["state"]
    )
    op.create_index(
        "ix_discovery_candidates_device_id", "discovery_candidates", ["device_id"]
    )
    op.create_index(
        "ix_discovery_candidates_last_run_id",
        "discovery_candidates",
        ["last_run_id"],
    )
    op.create_index(
        "uq_discovery_candidates_site_mac",
        "discovery_candidates",
        ["site_id", "mac"],
        unique=True,
        postgresql_where=sa.text("mac IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("discovery_candidates")
    op.drop_table("discovery_runs")
    op.drop_table("discovery_subnet_credentials")
    op.drop_table("discovery_subnets")
