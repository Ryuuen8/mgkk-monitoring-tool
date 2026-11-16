"""Add an optional SSH credential profile to devices.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column("ssh_credential_profile_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_devices_ssh_credential_profile",
        "devices",
        "credential_profiles",
        ["ssh_credential_profile_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_devices_ssh_credential_profile_id",
        "devices",
        ["ssh_credential_profile_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_devices_ssh_credential_profile_id", table_name="devices"
    )
    op.drop_constraint(
        "fk_devices_ssh_credential_profile", "devices", type_="foreignkey"
    )
    op.drop_column("devices", "ssh_credential_profile_id")
