"""Add routing snapshots, route rows, and OSPF/BGP neighbour state.

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "routing_snapshots",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("device_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("route_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("default_gateway", sa.String(length=64), nullable=True),
        sa.Column("default_interface", sa.String(length=128), nullable=True),
        sa.CheckConstraint(
            "route_count >= 0", name="ck_routing_snapshots_valid_route_count"
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_routing_snapshots_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_routing_snapshots"),
    )
    op.create_index(
        "ix_routing_snapshots_device_id", "routing_snapshots", ["device_id"]
    )
    op.create_index(
        "ix_routing_snapshots_captured_at", "routing_snapshots", ["captured_at"]
    )

    op.create_table(
        "routing_routes",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("destination", sa.String(length=64), nullable=False),
        sa.Column("prefix_length", sa.Integer(), nullable=False),
        sa.Column("next_hop", sa.String(length=64), nullable=True),
        sa.Column("out_interface", sa.String(length=128), nullable=True),
        sa.Column("protocol", sa.String(length=16), nullable=False),
        sa.Column("metric", sa.Integer(), nullable=True),
        sa.Column(
            "is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.CheckConstraint(
            "prefix_length >= 0 AND prefix_length <= 128",
            name="ck_routing_routes_valid_prefix",
        ),
        sa.CheckConstraint(
            "metric IS NULL OR metric >= 0", name="ck_routing_routes_valid_metric"
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["routing_snapshots.id"],
            name="fk_routing_routes_snapshot_id_routing_snapshots",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_routing_routes"),
    )
    op.create_index("ix_routing_routes_snapshot_id", "routing_routes", ["snapshot_id"])

    op.create_table(
        "routing_neighbors",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("device_id", sa.BigInteger(), nullable=False),
        sa.Column("protocol", sa.String(length=8), nullable=False),
        sa.Column("neighbor_id", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("state_code", sa.Integer(), nullable=True),
        sa.Column("area", sa.String(length=64), nullable=True),
        sa.Column("remote_as", sa.Integer(), nullable=True),
        sa.Column(
            "up", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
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
            "protocol IN ('ospf', 'bgp')",
            name="ck_routing_neighbors_valid_routing_neighbor_protocol",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_routing_neighbors_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_routing_neighbors"),
        sa.UniqueConstraint(
            "device_id",
            "protocol",
            "neighbor_id",
            name="uq_routing_neighbors_device_protocol_neighbor",
        ),
    )
    op.create_index(
        "ix_routing_neighbors_device_id", "routing_neighbors", ["device_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_routing_neighbors_device_id", table_name="routing_neighbors")
    op.drop_table("routing_neighbors")
    op.drop_index("ix_routing_routes_snapshot_id", table_name="routing_routes")
    op.drop_table("routing_routes")
    op.drop_index("ix_routing_snapshots_captured_at", table_name="routing_snapshots")
    op.drop_index("ix_routing_snapshots_device_id", table_name="routing_snapshots")
    op.drop_table("routing_snapshots")
