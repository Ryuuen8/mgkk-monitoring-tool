"""OIDC bearer-token verification and role-based authorization."""

from __future__ import annotations

import asyncio
import hmac
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

import httpx
import jwt
from fastapi import HTTPException, Request, WebSocket, status

JWKS_CACHE_SECONDS = 300.0
JWKS_TIMEOUT_SECONDS = 5.0


class AuthenticationError(Exception):
    """The token is missing, invalid, expired, or signed by an unknown key."""


class AuthenticationUnavailableError(Exception):
    """The identity provider or its signing keys cannot be reached."""


class AuthConfigurationError(AuthenticationUnavailableError):
    """The API is missing required OIDC settings."""


class Role(str, Enum):
    viewer = "viewer"
    operator = "operator"
    admin = "admin"


_ROLE_RANK = {Role.viewer: 1, Role.operator: 2, Role.admin: 3}


@dataclass(frozen=True)
class Principal:
    subject: str
    username: str
    roles: frozenset[str] = frozenset()

    @property
    def role(self) -> Role | None:
        for candidate in (Role.admin, Role.operator, Role.viewer):
            if candidate.value in self.roles:
                return candidate
        return None

    def has_role(self, minimum: Role) -> bool:
        role = self.role
        return role is not None and _ROLE_RANK[role] >= _ROLE_RANK[minimum]


class Authenticator(Protocol):
    async def verify(self, token: str) -> Principal: ...


# The single local user of a standalone install; no token is ever presented.
LOCAL_PRINCIPAL = Principal(
    subject="local", username="local", roles=frozenset({Role.admin.value})
)


def principal_from_claims(claims: dict[str, Any]) -> Principal:
    realm_access = claims.get("realm_access")
    raw_roles = realm_access.get("roles") if isinstance(realm_access, dict) else None
    known_roles = {role.value for role in Role}
    roles = (
        frozenset(role for role in raw_roles if role in known_roles)
        if isinstance(raw_roles, list)
        else frozenset()
    )
    subject = str(claims.get("sub") or claims.get("preferred_username") or "")
    username = str(claims.get("preferred_username") or subject)
    return Principal(subject=subject, username=username, roles=roles)


async def _fetch_jwks(url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(
        timeout=JWKS_TIMEOUT_SECONDS, trust_env=False
    ) as client:
        response = await client.get(url)
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, dict):
        raise TypeError("JWKS response must be an object")
    return data


class TokenVerifier:
    """Validates Keycloak access tokens against a cached realm JWKS."""

    def __init__(
        self,
        issuer: str,
        audience: str,
        *,
        jwks_url: str | None = None,
        jwks_loader: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        clock_skew_seconds: int = 30,
        cache_seconds: float = JWKS_CACHE_SECONDS,
    ) -> None:
        self.issuer = issuer.rstrip("/")
        self.audience = audience
        self.clock_skew_seconds = clock_skew_seconds
        self.cache_seconds = cache_seconds
        self._loader = jwks_loader or self._http_loader(jwks_url)
        self._keys: dict[str, jwt.PyJWK] = {}
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()

    @classmethod
    def from_env(cls) -> TokenVerifier:
        issuer = os.getenv("OIDC_ISSUER", "").strip().rstrip("/")
        if not issuer:
            raise AuthConfigurationError("OIDC_ISSUER is not configured")
        audience = os.getenv("OIDC_AUDIENCE", "mgkk-api").strip() or "mgkk-api"
        jwks_url = os.getenv("OIDC_JWKS_URL", "").strip()
        return cls(issuer, audience, jwks_url=jwks_url or None)

    def _http_loader(
        self, jwks_url: str | None
    ) -> Callable[[], Awaitable[dict[str, Any]]]:
        if not jwks_url:
            jwks_url = f"{self.issuer}/protocol/openid-connect/certs"

        async def load() -> dict[str, Any]:
            return await _fetch_jwks(jwks_url)

        return load

    async def verify(self, token: str) -> Principal:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError as exc:
            raise AuthenticationError("invalid token") from exc
        key = await self._key_for(header.get("kid"))
        try:
            claims = jwt.decode(
                token,
                key=key.key,
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.clock_skew_seconds,
                options={"require": ["exp"]},
            )
        except jwt.InvalidTokenError as exc:
            raise AuthenticationError("invalid or expired token") from exc
        principal = principal_from_claims(claims)
        if not principal.subject:
            raise AuthenticationError("token has no subject claim")
        return principal

    async def _key_for(self, kid: str | None) -> jwt.PyJWK:
        keys = await self._current_keys()
        if kid is None:
            if len(keys) == 1:
                return next(iter(keys.values()))
            raise AuthenticationError("token has no key id")
        if kid not in keys:
            keys = await self._load_keys(force=True)
        try:
            return keys[kid]
        except KeyError as exc:
            raise AuthenticationError("unknown signing key") from exc

    async def _current_keys(self) -> dict[str, jwt.PyJWK]:
        if self._keys and time.monotonic() - self._loaded_at < self.cache_seconds:
            return self._keys
        return await self._load_keys()

    async def _load_keys(self, *, force: bool = False) -> dict[str, jwt.PyJWK]:
        async with self._lock:
            if (
                not force
                and self._keys
                and time.monotonic() - self._loaded_at < self.cache_seconds
            ):
                return self._keys
            try:
                data = await self._loader()
                key_set = jwt.PyJWKSet.from_dict(data)
            except (httpx.HTTPError, ValueError) as exc:
                raise AuthenticationUnavailableError(
                    "signing keys are unavailable"
                ) from exc
            except jwt.PyJWTError as exc:
                raise AuthenticationUnavailableError(
                    "signing keys are malformed"
                ) from exc
            keys = {key.key_id: key for key in key_set.keys if key.key_id}
            if not keys:
                raise AuthenticationUnavailableError(
                    "signing keys are missing key ids"
                )
            self._keys = keys
            self._loaded_at = time.monotonic()
            return keys


def _request_principal(request: Request) -> Principal:
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, Principal):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


def authenticator_for_app(app: Any) -> Authenticator:
    authenticator = getattr(app.state, "authenticator", None)
    if authenticator is None:
        authenticator = TokenVerifier.from_env()
        app.state.authenticator = authenticator
    return authenticator


async def require_authenticated(request: Request) -> Principal:
    return _request_principal(request)


def require_role(minimum: Role) -> Callable[..., Awaitable[Principal]]:
    async def dependency(request: Request) -> Principal:
        principal = _request_principal(request)
        if not principal.has_role(minimum):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "this account lacks the required role",
            )
        return principal

    dependency.__name__ = f"require_{minimum.value}"
    return dependency


require_viewer = require_role(Role.viewer)
require_operator = require_role(Role.operator)
require_admin = require_role(Role.admin)


async def require_webhook_token(request: Request) -> None:
    expected = os.getenv("ALERT_WEBHOOK_TOKEN", "")
    if not expected:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "webhook token is not configured",
        )
    scheme, _, provided = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "invalid webhook token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def token_from_subprotocols(protocols: list[str]) -> str | None:
    for index, protocol in enumerate(protocols):
        if protocol.lower() == "bearer" and index + 1 < len(protocols):
            return protocols[index + 1]
        if protocol.lower().startswith("bearer."):
            return protocol[len("bearer.") :]
    return None


async def authenticate_websocket(
    websocket: WebSocket, authenticator: Authenticator
) -> Principal | None:
    from app import standalone

    if standalone.is_standalone():
        return LOCAL_PRINCIPAL
    protocols = list(websocket.scope.get("subprotocols") or [])
    token = token_from_subprotocols(protocols)
    if token is None:
        await websocket.close(code=4401, reason="authentication required")
        return None
    try:
        principal = await authenticator.verify(token)
    except (AuthenticationError, AuthenticationUnavailableError):
        await websocket.close(code=4401, reason="invalid or expired token")
        return None
    if not principal.has_role(Role.viewer):
        await websocket.close(code=4403, reason="insufficient role")
        return None
    return principal
