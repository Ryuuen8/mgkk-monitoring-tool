"""Add the monitoring profile and per-device ping settings.

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OS_FAMILIES_WITH_OTHER = (
    "os_family IS NULL OR os_family IN "
    "('routeros', 'ios', 'iosxe', 'nxos', 'linux', 'other')"
)
_OS_FAMILIES_WITHOUT_OTHER = (
    "os_family IS NULL OR os_family IN "
    "('routeros', 'ios', 'iosxe', 'nxos', 'linux')"
)


def upgrade() -> None:
    op.add_column(
        "devices", sa.Column("profile", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "devices",
        sa.Column(
            "profile_pinned",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "devices",
        sa.Column(
            "ping_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("5"),
        ),
    )
    op.add_column(
        "devices",
        sa.Column(
            "ping_timeout_seconds",
            sa.Float(),
            nullable=False,
            server_default=sa.text("2.0"),
        ),
    )
    op.create_check_constraint(
        op.f("ck_devices_ping_count_range"),
        "devices",
        "ping_count >= 1 AND ping_count <= 20",
    )
    op.create_check_constraint(
        op.f("ck_devices_ping_timeout_range"),
        "devices",
        "ping_timeout_seconds >= 0.1 AND ping_timeout_seconds <= 30",
    )

    # Widening the enum needs a constraint swap because os_family is stored as
    # VARCHAR + CHECK rather than a native PostgreSQL enum.
    op.drop_constraint(op.f("ck_devices_os_family"), "devices", type_="check")
    op.create_check_constraint(
        op.f("ck_devices_os_family"), "devices", _OS_FAMILIES_WITH_OTHER
    )


def downgrade() -> None:
    # The old constraint rejects "other", so clear those rows first.
    op.execute("UPDATE devices SET os_family = NULL WHERE os_family = 'other'")
    op.drop_constraint(op.f("ck_devices_os_family"), "devices", type_="check")
    op.create_check_constraint(
        op.f("ck_devices_os_family"), "devices", _OS_FAMILIES_WITHOUT_OTHER
    )

    op.drop_constraint(
        op.f("ck_devices_ping_timeout_range"), "devices", type_="check"
    )
    op.drop_constraint(
        op.f("ck_devices_ping_count_range"), "devices", type_="check"
    )
    op.drop_column("devices", "ping_timeout_seconds")
    op.drop_column("devices", "ping_count")
    op.drop_column("devices", "profile_pinned")
    op.drop_column("devices", "profile")
