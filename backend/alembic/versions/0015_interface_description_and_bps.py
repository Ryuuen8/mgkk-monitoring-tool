"""Store interface description and link speeds in bits per second.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "network_interfaces", "alias", new_column_name="description"
    )
    op.alter_column(
        "network_interfaces", "link_speed_mbps", new_column_name="speed_bps"
    )
    op.alter_column(
        "network_interfaces",
        "link_speed_override_mbps",
        new_column_name="speed_override_bps",
    )
    op.execute(
        "UPDATE network_interfaces SET speed_bps = speed_bps * 1000000 "
        "WHERE speed_bps IS NOT NULL"
    )
    op.execute(
        "UPDATE network_interfaces "
        "SET speed_override_bps = speed_override_bps * 1000000 "
        "WHERE speed_override_bps IS NOT NULL"
    )
    op.drop_constraint(
        "valid_link_speed_override", "network_interfaces", type_="check"
    )
    op.create_check_constraint(
        "valid_speed_override",
        "network_interfaces",
        "speed_override_bps IS NULL OR speed_override_bps > 0",
    )


def downgrade() -> None:
    op.drop_constraint("valid_speed_override", "network_interfaces", type_="check")
    op.execute(
        "UPDATE network_interfaces "
        "SET speed_override_bps = speed_override_bps / 1000000 "
        "WHERE speed_override_bps IS NOT NULL"
    )
    op.execute(
        "UPDATE network_interfaces SET speed_bps = speed_bps / 1000000 "
        "WHERE speed_bps IS NOT NULL"
    )
    op.alter_column(
        "network_interfaces",
        "speed_override_bps",
        new_column_name="link_speed_override_mbps",
    )
    op.alter_column(
        "network_interfaces", "speed_bps", new_column_name="link_speed_mbps"
    )
    op.alter_column(
        "network_interfaces", "description", new_column_name="alias"
    )
    op.create_check_constraint(
        "valid_link_speed_override",
        "network_interfaces",
        "link_speed_override_mbps IS NULL OR link_speed_override_mbps > 0",
    )
