"""Re-encrypt stored credential secrets with the current primary Fernet key."""

import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CredentialProfile
from app.services.credentials import (
    CredentialConfigurationError,
    reencrypt_secret,
)


async def reencrypt_credentials(
    session: AsyncSession, *, new_key: str | None = None
) -> int:
    """Rotate every stored secret in one transaction; return profiles updated."""
    key = new_key or os.getenv("ENCRYPTION_KEY")
    if not key:
        raise CredentialConfigurationError("ENCRYPTION_KEY must be set to rotate")
    if not os.getenv("ENCRYPTION_KEY_OLD"):
        raise CredentialConfigurationError(
            "ENCRYPTION_KEY_OLD must hold the previous key during rotation"
        )

    profiles = list(await session.scalars(select(CredentialProfile)))
    for profile in profiles:
        profile.secret_ciphertext = reencrypt_secret(profile.secret_ciphertext, key)
        if profile.privacy_secret_ciphertext is not None:
            profile.privacy_secret_ciphertext = reencrypt_secret(
                profile.privacy_secret_ciphertext, key
            )
    await session.commit()
    return len(profiles)
