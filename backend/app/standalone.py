"""Standalone (single PC, offline) mode.

``APP_MODE=standalone`` turns the service into a self-contained desktop backend:
SQLite storage, no Keycloak, no Redis, no Prometheus requirement, and an
in-process poll scheduler. The server deployment is unchanged.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

STANDALONE_MODE = "standalone"
DEFAULT_DATA_DIR = Path.home() / ".mgkk-monitor"


def is_standalone() -> bool:
    return os.getenv("APP_MODE", "").strip().lower() == STANDALONE_MODE


def data_dir() -> Path:
    """Directory holding the SQLite file and generated config."""
    raw = os.getenv("MGKK_DATA_DIR", "").strip()
    root = Path(raw).expanduser() if raw else DEFAULT_DATA_DIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def database_url() -> str:
    return f"sqlite+aiosqlite:///{(data_dir() / 'mgkk.db').as_posix()}"


def configure_encryption_key() -> None:
    """Load or create the local key used to encrypt device credentials."""
    if os.getenv("ENCRYPTION_KEY") or os.getenv("CREDENTIAL_ENCRYPTION_KEY"):
        return

    from cryptography.fernet import Fernet

    key_path = data_dir() / "credential.key"
    key: str | None = None
    for _ in range(50):
        try:
            with key_path.open("x", encoding="ascii") as handle:
                key = Fernet.generate_key().decode("ascii")
                handle.write(key)
                handle.flush()
                os.fsync(handle.fileno())
            break
        except FileExistsError:
            try:
                key = key_path.read_text(encoding="ascii").strip()
            except OSError as exc:
                raise RuntimeError(f"Cannot read {key_path}: {exc}") from exc
            if key:
                break
            time.sleep(0.02)
        except OSError as exc:
            raise RuntimeError(f"Cannot create {key_path}: {exc}") from exc

    if not key:
        raise RuntimeError(f"Credential encryption key is empty: {key_path}")
    try:
        Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError(f"Invalid credential encryption key: {key_path}") from exc
    os.environ["ENCRYPTION_KEY"] = key


async def ensure_schema() -> None:
    """Create every table on first run (standalone builds do not use Alembic)."""
    import app.models  # noqa: F401  (registers all tables on Base.metadata)
    from app.db.base import Base
    from app.db.session import engine

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    logger.info("Standalone schema ready in %s", data_dir())


async def seed_defaults() -> None:
    """Give a fresh install one site so devices can be added immediately."""
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.site import Site

    async with SessionLocal() as session:
        exists = await session.scalar(select(Site.id).limit(1))
        if exists is not None:
            return
        session.add(Site(code="LOCAL", name="Local lab"))
        await session.commit()
        logger.info("Seeded the default 'Local lab' site")


class LocalLock:
    """In-process stand-in for the Redis locks used by the server build."""

    def __init__(self) -> None:
        self._held: dict[str, float] = {}

    def acquire(self, key: str, ttl_seconds: float) -> bool:
        moment = time.monotonic()
        expiry = self._held.get(key)
        if expiry is not None and expiry > moment:
            return False
        self._held[key] = moment + max(1.0, ttl_seconds)
        return True

    def release(self, key: str) -> None:
        self._held.pop(key, None)


local_locks = LocalLock()


def run_in_background(coro: Any, name: str) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro, name=name)
    task.add_done_callback(_log_task_failure)
    return task


def _log_task_failure(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    error = task.exception()
    if error is not None and not isinstance(error, asyncio.CancelledError):
        logger.error("%s stopped: %s", task.get_name(), error, exc_info=error)
