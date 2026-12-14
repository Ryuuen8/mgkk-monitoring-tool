"""Column types that work on both PostgreSQL (server) and SQLite (standalone).

The server deployment keeps the native PostgreSQL types so existing databases and
Alembic revisions stay untouched. The standalone build (one PC, no Docker) gets
portable fallbacks through ``with_variant``.
"""

from __future__ import annotations

from sqlalchemy import JSON, BigInteger, Integer, String, text
from sqlalchemy.dialects.postgresql import CIDR, INET, JSONB, MACADDR
from sqlalchemy.sql.elements import TextClause

# SQLite only auto-increments a column declared exactly INTEGER PRIMARY KEY.
BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")

# JSONB documents (audit payloads, alert labels, snapshots, ...).
JSON_DOC = JSON().with_variant(JSONB(), "postgresql")

# Device management address / MAC address.
IP_ADDRESS = String(45).with_variant(INET(), "postgresql")
MAC_ADDRESS = String(17).with_variant(MACADDR(), "postgresql")

# Discovery subnets ("10.0.0.0/24").
CIDR_VALUE = String(64).with_variant(CIDR(), "postgresql")

# Portable "empty document" default for JSON_DOC columns.
EMPTY_JSON: TextClause = text("'{}'")
