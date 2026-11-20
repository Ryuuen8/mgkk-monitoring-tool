"""DB fixtures. Needs a PostgreSQL database; skipped if unreachable.

Set TEST_DATABASE_URL (or put it in the repository .env), e.g.
    postgresql+asyncpg://mgkk:local-dev-password@localhost:5433/mgkk_test
"""

import os
import re
import shutil
import socket
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import app.models
import pytest
import pytest_asyncio
from app.db.base import Base
from app.db.session import get_session
from app.main import app
from app.security import AuthenticationError, Principal
from dotenv import load_dotenv
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

load_dotenv()

TEST_ADMIN_TOKEN = "test-admin-token"
TEST_OPERATOR_TOKEN = "test-operator-token"
TEST_VIEWER_TOKEN = "test-viewer-token"
TEST_WEBHOOK_TOKEN = "test-webhook-token"


class FakeAuthenticator:
    """Maps opaque test tokens to principals instead of calling Keycloak."""

    def __init__(self, tokens: dict[str, Principal]) -> None:
        self._tokens = tokens

    async def verify(self, token: str) -> Principal:
        try:
            return self._tokens[token]
        except KeyError as exc:
            raise AuthenticationError("invalid token") from exc


@pytest.fixture(autouse=True)
def authenticator() -> Iterator[FakeAuthenticator]:
    previous = getattr(app.state, "authenticator", None)
    fake = FakeAuthenticator(
        {
            TEST_ADMIN_TOKEN: Principal(
                subject="admin-1", username="admin", roles=frozenset({"admin"})
            ),
            TEST_OPERATOR_TOKEN: Principal(
                subject="operator-1",
                username="operator",
                roles=frozenset({"operator"}),
            ),
            TEST_VIEWER_TOKEN: Principal(
                subject="viewer-1", username="viewer", roles=frozenset({"viewer"})
            ),
        }
    )
    app.state.authenticator = fake
    yield fake
    app.state.authenticator = previous


@pytest.fixture(autouse=True)
def alert_webhook_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALERT_WEBHOOK_TOKEN", TEST_WEBHOOK_TOKEN)


@pytest.fixture(autouse=True)
def httpx_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop bracketed IPv6 hosts that httpx 0.28 cannot parse as NO_PROXY entries."""

    entries = [
        entry
        for entry in os.getenv("NO_PROXY", "").split(",")
        if entry.strip() not in {"[::1]", "::1"}
    ]
    monkeypatch.setenv("NO_PROXY", ",".join(entries))

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://mgkk:local-dev-password@localhost:5433/mgkk_test",
)

WALKS_DIR = Path(__file__).parent / "fixtures" / "walks"


@dataclass(frozen=True)
class SnmpsimAgent:
    """A running snmpsim agent serving one recorded walk."""

    host: str
    port: int
    community: str


@pytest.fixture
def snmpsim_agent(
    tmp_path: Path,
) -> Iterator[Callable[..., SnmpsimAgent]]:
    """Start snmpsim agents serving fixture walks on ephemeral UDP ports.

    Call the returned factory with a walk filename (relative to
    ``tests/fixtures/walks``) or an absolute path. Each agent gets its own
    data directory and the file is renamed to the community string, which is
    how snmpsim selects the simulated device.  ``extra`` adds more
    community-to-walk pairs to the same agent, which is how Cisco
    ``community@vlan`` walks are replayed.
    """

    processes: list[subprocess.Popen[bytes]] = []

    def resolve(walk: str | Path) -> Path:
        source = Path(walk)
        if not source.is_absolute():
            source = WALKS_DIR / source
        if not source.is_file():
            raise FileNotFoundError(f"walk fixture not found: {source}")
        return source

    def start(
        walk: str | Path,
        *,
        community: str = "public",
        extra: dict[str, str | Path] | None = None,
    ) -> SnmpsimAgent:
        walks = {community: resolve(walk)}
        for name, path in (extra or {}).items():
            walks[name] = resolve(path)

        data_dir = tmp_path / f"agent-{len(processes)}"
        data_dir.mkdir()
        for name, source in walks.items():
            if not re.fullmatch(r"[A-Za-z0-9_.@-]+", name):
                raise ValueError("community must be filename-safe")
            shutil.copyfile(source, data_dir / f"{name}.snmprec")

        executable = shutil.which("snmpsim-command-responder")
        if executable is None:  # pragma: no cover - dev dependency
            pytest.skip("snmpsim-command-responder is not installed")

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])

        processes.append(
            subprocess.Popen(
                [
                    executable,
                    f"--data-dir={data_dir}",
                    f"--agent-udpv4-endpoint=127.0.0.1:{port}",
                    "--log-level=error",
                    "--quiet",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
        return SnmpsimAgent(host="127.0.0.1", port=port, community=community)

    yield start

    for process in processes:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover - stuck agent
            process.kill()


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine(TEST_DATABASE_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
    except (OSError, SQLAlchemyError) as exc:  # pragma: no cover
        await engine.dispose()
        pytest.skip(f"PostgreSQL not available: {exc}")

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(session):
    """Sessionmaker on the same test database, for concurrent poll tasks."""
    assert session.bind is not None
    return async_sessionmaker(session.bind, expire_on_commit=False)


@pytest_asyncio.fixture
async def client(session, authenticator: FakeAuthenticator):
    """HTTP client whose routes share the test fixture's database session."""

    async def override_get_session():
        yield session

    app.dependency_overrides[get_session] = override_get_session
    transport = ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {TEST_ADMIN_TOKEN}"}
    async with AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as http:
        yield http
    app.dependency_overrides.pop(get_session, None)
