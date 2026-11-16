"""Add profile coverage flag and generic SSH credentials.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CREDENTIAL_TYPES_WITH_SSH = (
    "snmp_v2c",
    "snmp_v3",
    "routeros_api",
    "cisco_restconf",
    "cisco_ssh",
    "ssh",
)
_CREDENTIAL_TYPES_WITHOUT_SSH = (
    "snmp_v2c",
    "snmp_v3",
    "routeros_api",
    "cisco_restconf",
    "cisco_ssh",
)


def _credential_type_check(types: Sequence[str]) -> str:
    quoted = ", ".join(repr(value) for value in types)
    return f"credential_type IN ({quoted})"


def _username_check(include_ssh: bool) -> str:
    ssh_types = (
        "'routeros_api', 'cisco_restconf', 'cisco_ssh', 'ssh'"
        if include_ssh
        else "'routeros_api', 'cisco_restconf', 'cisco_ssh'"
    )
    return (
        "(credential_type = 'snmp_v2c' AND username IS NULL AND "
        "auth_protocol IS NULL AND privacy_protocol IS NULL) OR "
        "(credential_type = 'snmp_v3' AND username IS NOT NULL AND "
        "auth_protocol IN ('sha', 'sha256') AND "
        "privacy_protocol IN ('none', 'aes128')) OR "
        f"(credential_type IN ({ssh_types}) "
        "AND username IS NOT NULL AND "
        "auth_protocol IS NULL AND privacy_protocol IS NULL)"
    )


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column(
            "basic_metrics_only",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.execute(
        "UPDATE devices SET basic_metrics_only = true "
        "WHERE check_type = 'snmp' AND profile IS NULL"
    )

    op.drop_constraint(
        op.f("ck_credential_profiles_credential_type"),
        "credential_profiles",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_credential_profiles_credential_type"),
        "credential_profiles",
        _credential_type_check(_CREDENTIAL_TYPES_WITH_SSH),
    )
    op.drop_constraint(
        op.f("ck_credential_profiles_valid_username"),
        "credential_profiles",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_credential_profiles_valid_username"),
        "credential_profiles",
        _username_check(include_ssh=True),
    )


def downgrade() -> None:
    op.execute(
        "UPDATE credential_profiles SET credential_type = 'cisco_ssh' "
        "WHERE credential_type = 'ssh'"
    )
    op.drop_constraint(
        op.f("ck_credential_profiles_valid_username"),
        "credential_profiles",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_credential_profiles_valid_username"),
        "credential_profiles",
        _username_check(include_ssh=False),
    )
    op.drop_constraint(
        op.f("ck_credential_profiles_credential_type"),
        "credential_profiles",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_credential_profiles_credential_type"),
        "credential_profiles",
        _credential_type_check(_CREDENTIAL_TYPES_WITHOUT_SSH),
    )
    op.drop_column("devices", "basic_metrics_only")
