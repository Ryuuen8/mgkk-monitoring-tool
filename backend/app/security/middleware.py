"""HTTP middleware that requires a valid OIDC token on every API route."""

from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app import standalone
from app.security.auth import (
    LOCAL_PRINCIPAL,
    AuthConfigurationError,
    AuthenticationError,
    AuthenticationUnavailableError,
    Authenticator,
    authenticator_for_app,
)

PUBLIC_PATHS = frozenset({"/health", "/api/health", "/metrics"})
# Alertmanager authenticates with its own service token inside the route.
SERVICE_PATHS = frozenset({"/api/v1/alerts/webhook"})


def _unauthorized(detail: str) -> JSONResponse:
    return JSONResponse(
        {"detail": detail},
        status_code=status.HTTP_401_UNAUTHORIZED,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _unavailable() -> JSONResponse:
    return JSONResponse(
        {"detail": "authentication is not configured"},
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _authenticator_for(request: Request) -> Authenticator:
    return authenticator_for_app(request.app)


class AuthenticationMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        path = request.url.path.rstrip("/") or "/"
        if not path.startswith("/api") or path in PUBLIC_PATHS:
            return await call_next(request)
        if path in SERVICE_PATHS:
            return await call_next(request)

        # Standalone (single-PC) mode has no identity provider: the local user
        # owns the machine and therefore owns the inventory.
        if standalone.is_standalone():
            request.state.principal = LOCAL_PRINCIPAL
            return await call_next(request)

        try:
            authenticator = _authenticator_for(request)
        except AuthConfigurationError:
            return _unavailable()

        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            return _unauthorized("authentication required")

        try:
            principal = await authenticator.verify(token)
        except AuthenticationError:
            return _unauthorized("invalid or expired token")
        except AuthenticationUnavailableError:
            return JSONResponse(
                {"detail": "authentication service is unavailable"},
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        request.state.principal = principal
        return await call_next(request)
