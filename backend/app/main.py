import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from starlette.middleware.base import RequestResponseEndpoint

from app import standalone
from app.api.routes import (
    alerts,
    audit,
    credential_profiles,
    device_groups,
    devices,
    discovery,
    profile_files,
    sites,
    v1,
)
from app.db.session import engine
from app.profiles import load_profiles
from app.security import AuthenticationMiddleware
from app.services.events import close_redis
from app.worker import run_poller


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    load_profiles()
    poller: asyncio.Task[None] | None = None
    if standalone.is_standalone():
        standalone.configure_encryption_key()
        await standalone.ensure_schema()
        await standalone.seed_defaults()
        # One process owns scheduling, polling, and the API in a desktop build.
        poller = standalone.run_in_background(run_poller(), "standalone-poller")
    try:
        yield
    finally:
        if poller is not None:
            poller.cancel()
            with suppress(asyncio.CancelledError):
                await poller
        await close_redis()
        await engine.dispose()


app = FastAPI(title="MGKK Monitoring API", lifespan=lifespan)
app.add_middleware(AuthenticationMiddleware)
app.include_router(sites.router, prefix="/api")
app.include_router(v1.router)
app.include_router(alerts.router)
app.include_router(device_groups.router, prefix="/api")
app.include_router(credential_profiles.router, prefix="/api")
app.include_router(devices.router, prefix="/api")
app.include_router(discovery.router, prefix="/api")
app.include_router(audit.router)
app.include_router(profile_files.router)

http_requests_total = Counter(
    "http_requests_total",
    "Total HTTP requests",
)


@app.middleware("http")
async def count_http_requests(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    response = await call_next(request)
    http_requests_total.inc()
    return response


@app.get("/health")
@app.get("/api/health", include_in_schema=False)
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def _web_dist() -> Path | None:
    """Directory holding the built frontend, when this build ships one."""
    configured = os.getenv("WEB_DIST", "").strip()
    if not configured:
        return None
    dist = Path(configured).expanduser().resolve()
    if not (dist / "index.html").is_file():
        return None
    return dist


web_dist = _web_dist()

if web_dist is not None:
    dist: Path = web_dist

    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> Response:
        """Serve the React single-page app, including client-side routes."""
        if path.startswith(("api/", "metrics")):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
        if path:
            candidate = (dist / path).resolve()
            if candidate.is_file() and dist in candidate.parents:
                return FileResponse(candidate)
        return FileResponse(dist / "index.html")
