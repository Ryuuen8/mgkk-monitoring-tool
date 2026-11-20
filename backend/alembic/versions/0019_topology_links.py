"""Add canonical topology links and per-device collection state.

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- raw adjacencies keep the advertised chassis MAC -------------------
    op.add_column(
        "device_neighbors",
        sa.Column("remote_mac", sa.String(length=64), nullable=True),
    )

    # --- canonical, two-sided links -----------------------------------------
    op.create_table(
        "topology_links",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("site_id", sa.BigInteger(), nullable=False),
        sa.Column("source_device_id", sa.BigInteger(), nullable=False),
        sa.Column("target_device_id", sa.BigInteger(), nullable=True),
        sa.Column("source_interface", sa.String(length=255), nullable=True),
        sa.Column("target_interface", sa.String(length=255), nullable=True),
        sa.Column("protocol", sa.String(length=16), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default="active", nullable=False
        ),
        sa.Column("link_key", sa.String(length=512), nullable=False),
        sa.Column("target_name", sa.String(length=255), nullable=True),
        sa.Column("target_address", sa.String(length=64), nullable=True),
        sa.Column("target_platform", sa.String(length=255), nullable=True),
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
        sa.CheckConstraint(
            "status IN ('active', 'stale')",
            name="ck_topology_links_valid_link_status",
        ),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name="fk_topology_links_site_id_sites"
        ),
        sa.ForeignKeyConstraint(
            ["source_device_id"],
            ["devices.id"],
            name="fk_topology_links_source_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_device_id"],
            ["devices.id"],
            name="fk_topology_links_target_device_id_devices",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_topology_links"),
        sa.UniqueConstraint("link_key", name="uq_topology_links_link_key"),
    )
    op.create_index("ix_topology_links_site_id", "topology_links", ["site_id"])
    op.create_index(
        "ix_topology_links_source_device_id",
        "topology_links",
        ["source_device_id"],
    )
    op.create_index(
        "ix_topology_links_target_device_id",
        "topology_links",
        ["target_device_id"],
    )

    # --- last success/failure per collection kind ---------------------------
    op.create_table(
        "device_collection_state",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("device_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="ok", nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "status IN ('ok', 'error')",
            name="ck_device_collection_state_valid_collection_status",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_device_collection_state_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_device_collection_state"),
        sa.UniqueConstraint(
            "device_id",
            "kind",
            name="uq_device_collection_state_device_kind",
        ),
    )
    op.create_index(
        "ix_device_collection_state_device_id",
        "device_collection_state",
        ["device_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_device_collection_state_device_id",
        table_name="device_collection_state",
    )
    op.drop_table("device_collection_state")
    op.drop_index("ix_topology_links_target_device_id", table_name="topology_links")
    op.drop_index("ix_topology_links_source_device_id", table_name="topology_links")
    op.drop_index("ix_topology_links_site_id", table_name="topology_links")
    op.drop_table("topology_links")
    op.drop_column("device_neighbors", "remote_mac")
