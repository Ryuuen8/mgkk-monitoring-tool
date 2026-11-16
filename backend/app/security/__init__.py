"""OIDC authentication, role checks, and the internal webhook token."""

from app.security.auth import (
    AuthConfigurationError,
    AuthenticationError,
    AuthenticationUnavailableError,
    Authenticator,
    Principal,
    Role,
    TokenVerifier,
    authenticate_websocket,
    authenticator_for_app,
    principal_from_claims,
    require_admin,
    require_authenticated,
    require_operator,
    require_viewer,
    require_webhook_token,
    token_from_subprotocols,
)
from app.security.middleware import AuthenticationMiddleware

__all__ = [
    "AuthConfigurationError",
    "AuthenticationError",
    "AuthenticationMiddleware",
    "AuthenticationUnavailableError",
    "Authenticator",
    "Principal",
    "Role",
    "TokenVerifier",
    "authenticate_websocket",
    "authenticator_for_app",
    "principal_from_claims",
    "require_admin",
    "require_authenticated",
    "require_operator",
    "require_viewer",
    "require_webhook_token",
    "token_from_subprotocols",
]
