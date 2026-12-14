"""Async engine and session factory."""

import os
from collections.abc import AsyncIterator

from dotenv import load_dotenv
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app import standalone

# Load the repository .env (if any); real environment variables win. Inside
# Docker the file is absent and DATABASE_URL comes from Compose.
load_dotenv()

SERVER_DATABASE_URL = (
    "postgresql+asyncpg://mgkk:local-dev-password@localhost:5433/mgkk"
)


def _database_url() -> str:
    configured = os.getenv("DATABASE_URL", "").strip()
    if standalone.is_standalone():
        # A developer .env may still point at Postgres; the standalone build is
        # always SQLite unless an explicit SQLite URL is given.
        if configured.startswith("sqlite"):
            return configured
        return standalone.database_url()
    return configured or SERVER_DATABASE_URL


DATABASE_URL = _database_url()
IS_SQLITE = DATABASE_URL.startswith("sqlite")

engine: AsyncEngine = create_async_engine(
    DATABASE_URL,
    pool_pre_ping=not IS_SQLITE,
    connect_args={"check_same_thread": False} if IS_SQLITE else {},
)

if IS_SQLITE:

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_connection: object, _record: object) -> None:
        """WAL keeps reads responsive while the poller writes."""
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


# expire_on_commit=False avoids implicit lazy loads after commit, which fail
# in async code.
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with SessionLocal() as session:
        yield session
