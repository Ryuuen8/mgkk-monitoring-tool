"""OIDC access-token verification and WebSocket subprotocol parsing."""

import json
import time
from typing import Any

import httpx
import jwt
import pytest
from app.security import (
    AuthConfigurationError,
    AuthenticationError,
    AuthenticationUnavailableError,
    Principal,
    Role,
    TokenVerifier,
    principal_from_claims,
    token_from_subprotocols,
)
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

ISSUER = "https://auth.mgkk.internal/realms/mgkk"
AUDIENCE = "mgkk-api"
KID = "test-key"


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def jwks(signing_key: rsa.RSAPrivateKey) -> dict[str, Any]:
    jwk = json.loads(RSAAlgorithm.to_jwk(signing_key.public_key()))
    jwk.update({"kid": KID, "alg": "RS256", "use": "sig"})
    return {"keys": [jwk]}


def _token(
    signing_key: rsa.RSAPrivateKey,
    *,
    kid: str = KID,
    omit: tuple[str, ...] = (),
    **overrides: Any,
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": "user-1",
        "preferred_username": "alice",
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + 300,
        "realm_access": {"roles": ["operator"]},
    }
    for claim in omit:
        claims.pop(claim, None)
    claims.update(overrides)
    pem = signing_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return jwt.encode(claims, pem, algorithm="RS256", headers={"kid": kid})


def _verifier(
    jwks: dict[str, Any],
    *calls: list[int],
) -> TokenVerifier:
    async def load() -> dict[str, Any]:
        if calls:
            calls[0].append(1)
        return jwks

    return TokenVerifier(ISSUER, AUDIENCE, jwks_loader=load)


async def test_valid_token_becomes_principal_with_realm_roles(
    signing_key: rsa.RSAPrivateKey, jwks: dict[str, Any]
) -> None:
    verifier = _verifier(jwks)

    principal = await verifier.verify(_token(signing_key))

    assert principal == Principal(
        subject="user-1", username="alice", roles=frozenset({"operator"})
    )
    assert principal.role is Role.operator
    assert principal.has_role(Role.viewer)
    assert not principal.has_role(Role.admin)


async def test_token_without_sub_falls_back_to_preferred_username(
    signing_key: rsa.RSAPrivateKey, jwks: dict[str, Any]
) -> None:
    token = _token(signing_key, omit=("sub",))

    principal = await _verifier(jwks).verify(token)

    assert principal == Principal(
        subject="alice", username="alice", roles=frozenset({"operator"})
    )


async def test_token_without_identity_is_rejected(
    signing_key: rsa.RSAPrivateKey, jwks: dict[str, Any]
) -> None:
    token = _token(signing_key, omit=("sub", "preferred_username"))

    with pytest.raises(AuthenticationError):
        await _verifier(jwks).verify(token)


async def test_expired_token_is_rejected(
    signing_key: rsa.RSAPrivateKey, jwks: dict[str, Any]
) -> None:
    token = _token(signing_key, exp=int(time.time()) - 120)

    with pytest.raises(AuthenticationError):
        await _verifier(jwks).verify(token)


async def test_wrong_audience_or_issuer_is_rejected(
    signing_key: rsa.RSAPrivateKey, jwks: dict[str, Any]
) -> None:
    verifier = _verifier(jwks)

    with pytest.raises(AuthenticationError):
        await verifier.verify(_token(signing_key, aud="another-api"))
    with pytest.raises(AuthenticationError):
        await verifier.verify(_token(signing_key, iss="https://evil.invalid/realms/mgkk"))


async def test_unknown_signing_key_refreshes_jwks_once(
    signing_key: rsa.RSAPrivateKey, jwks: dict[str, Any]
) -> None:
    calls: list[int] = []

    with pytest.raises(AuthenticationError):
        await _verifier(jwks, calls).verify(_token(signing_key, kid="rotated-key"))

    assert len(calls) == 2


async def test_unavailable_jwks_is_reported_separately(
    signing_key: rsa.RSAPrivateKey,
) -> None:
    async def load() -> dict[str, Any]:
        raise httpx.ConnectError("keycloak is down")

    verifier = TokenVerifier(ISSUER, AUDIENCE, jwks_loader=load)

    with pytest.raises(AuthenticationUnavailableError):
        await verifier.verify(_token(signing_key))


async def test_empty_jwks_is_reported_as_unavailable(
    signing_key: rsa.RSAPrivateKey,
) -> None:
    async def load() -> dict[str, Any]:
        return {"keys": []}

    verifier = TokenVerifier(ISSUER, AUDIENCE, jwks_loader=load)

    with pytest.raises(AuthenticationUnavailableError):
        await verifier.verify(_token(signing_key))


async def test_no_known_role_grants_no_access(
    signing_key: rsa.RSAPrivateKey, jwks: dict[str, Any]
) -> None:
    token = _token(signing_key, realm_access={"roles": ["superuser", "offline_access"]})

    principal = await _verifier(jwks).verify(token)

    assert principal.roles == frozenset()
    assert principal.role is None
    assert not principal.has_role(Role.viewer)


def test_principal_role_hierarchy() -> None:
    admin = principal_from_claims(
        {"sub": "1", "preferred_username": "root", "realm_access": {"roles": ["admin"]}}
    )
    viewer = principal_from_claims(
        {"sub": "2", "preferred_username": "read", "realm_access": {"roles": ["viewer"]}}
    )

    assert admin.has_role(Role.admin)
    assert admin.has_role(Role.operator)
    assert admin.has_role(Role.viewer)
    assert not viewer.has_role(Role.operator)
    assert principal_from_claims({"sub": "3"}).roles == frozenset()


def test_websocket_token_comes_from_offered_subprotocols() -> None:
    assert token_from_subprotocols(["bearer", "jwt-value"]) == "jwt-value"
    assert token_from_subprotocols(["Bearer", "jwt-value"]) == "jwt-value"
    assert token_from_subprotocols(["bearer.jwt-value"]) == "jwt-value"
    assert token_from_subprotocols(["chat", "jwt-value"]) is None
    assert token_from_subprotocols([]) is None


def test_oidc_settings_are_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OIDC_ISSUER", raising=False)
    monkeypatch.delenv("OIDC_JWKS_URL", raising=False)

    with pytest.raises(AuthConfigurationError):
        TokenVerifier.from_env()


def test_oidc_settings_use_internal_jwks_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OIDC_ISSUER", ISSUER + "/")
    monkeypatch.setenv("OIDC_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("OIDC_JWKS_URL", "http://keycloak:8080/realms/mgkk/certs")

    verifier = TokenVerifier.from_env()

    assert verifier.issuer == ISSUER
    assert verifier.audience == AUDIENCE
