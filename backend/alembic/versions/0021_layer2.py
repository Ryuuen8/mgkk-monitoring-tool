"""Add VLAN, MAC and spanning-tree tables for Layer 2 collection.

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "layer2_vlans",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("device_id", sa.BigInteger(), nullable=False),
        sa.Column("vlan_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default="active", nullable=False
        ),
        sa.Column(
            "source", sa.String(length=16), server_default="snmp", nullable=False
        ),
        sa.CheckConstraint(
            "vlan_id >= 1 AND vlan_id <= 4094", name="valid_layer2_vlan_id"
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_layer2_vlans_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_layer2_vlans"),
        sa.UniqueConstraint(
            "device_id", "vlan_id", name="uq_layer2_vlans_device_vlan"
        ),
    )
    op.create_index(
        "ix_layer2_vlans_device_id", "layer2_vlans", ["device_id"]
    )

    op.create_table(
        "layer2_vlan_ports",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("device_id", sa.BigInteger(), nullable=False),
        sa.Column("interface", sa.String(length=255), nullable=False),
        sa.Column("vlan_id", sa.Integer(), nullable=False),
        sa.Column("tagged", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("pvid", sa.Boolean(), server_default="false", nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_layer2_vlan_ports_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_layer2_vlan_ports"),
        sa.UniqueConstraint(
            "device_id",
            "interface",
            "vlan_id",
            name="uq_layer2_vlan_ports_device_interface_vlan",
        ),
    )
    op.create_index(
        "ix_layer2_vlan_ports_device_id", "layer2_vlan_ports", ["device_id"]
    )

    op.create_table(
        "mac_entries",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("device_id", sa.BigInteger(), nullable=False),
        sa.Column("vlan_id", sa.Integer(), server_default="0", nullable=False),
        sa.Column("mac", sa.String(length=32), nullable=False),
        sa.Column("interface", sa.String(length=255), nullable=True),
        sa.Column(
            "entry_type", sa.String(length=16), server_default="dynamic", nullable=False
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
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_mac_entries_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_mac_entries"),
        sa.UniqueConstraint(
            "device_id", "vlan_id", "mac", name="uq_mac_entries_device_vlan_mac"
        ),
    )
    op.create_index("ix_mac_entries_device_id", "mac_entries", ["device_id"])
    op.create_index("ix_mac_entries_last_seen_at", "mac_entries", ["last_seen_at"])

    op.create_table(
        "stp_bridges",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("device_id", sa.BigInteger(), nullable=False),
        sa.Column("vlan_id", sa.Integer(), server_default="0", nullable=False),
        sa.Column("bridge_address", sa.String(length=32), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=True),
        sa.Column("root_address", sa.String(length=32), nullable=True),
        sa.Column("root_port", sa.String(length=255), nullable=True),
        sa.Column("is_root", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "topology_changes", sa.BigInteger(), server_default="0", nullable=False
        ),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_stp_bridges_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_stp_bridges"),
        sa.UniqueConstraint(
            "device_id", "vlan_id", name="uq_stp_bridges_device_vlan"
        ),
    )
    op.create_index("ix_stp_bridges_device_id", "stp_bridges", ["device_id"])

    op.create_table(
        "stp_ports",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("device_id", sa.BigInteger(), nullable=False),
        sa.Column("vlan_id", sa.Integer(), server_default="0", nullable=False),
        sa.Column("interface", sa.String(length=255), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=True),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_stp_ports_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_stp_ports"),
        sa.UniqueConstraint(
            "device_id",
            "vlan_id",
            "interface",
            name="uq_stp_ports_device_vlan_interface",
        ),
    )
    op.create_index("ix_stp_ports_device_id", "stp_ports", ["device_id"])


def downgrade() -> None:
    op.drop_index("ix_stp_ports_device_id", table_name="stp_ports")
    op.drop_table("stp_ports")
    op.drop_index("ix_stp_bridges_device_id", table_name="stp_bridges")
    op.drop_table("stp_bridges")
    op.drop_index("ix_mac_entries_last_seen_at", table_name="mac_entries")
    op.drop_index("ix_mac_entries_device_id", table_name="mac_entries")
    op.drop_table("mac_entries")
    op.drop_index("ix_layer2_vlan_ports_device_id", table_name="layer2_vlan_ports")
    op.drop_table("layer2_vlan_ports")
    op.drop_index("ix_layer2_vlans_device_id", table_name="layer2_vlans")
    op.drop_table("layer2_vlans")
