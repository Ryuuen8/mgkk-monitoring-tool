"""Fernet key rotation keeps stored secrets readable with the new key."""

import pytest
from app.models import CredentialProfile
from app.services.credentials import (
    CredentialConfigurationError,
    decrypt_secret,
    encrypt_secret,
)
from app.services.rotation import reencrypt_credentials
from cryptography.fernet import Fernet


async def test_reencrypt_credentials_switches_to_new_key(
    session, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    monkeypatch.setenv("ENCRYPTION_KEY", old_key)
    monkeypatch.delenv("ENCRYPTION_KEY_OLD", raising=False)

    profile = CredentialProfile(
        name="Rotation test",
        credential_type="snmp_v2c",
        port=161,
        secret_ciphertext=encrypt_secret("readonly-community"),
    )
    session.add(profile)
    await session.commit()
    old_ciphertext = profile.secret_ciphertext

    monkeypatch.setenv("ENCRYPTION_KEY", new_key)
    monkeypatch.setenv("ENCRYPTION_KEY_OLD", old_key)
    rotated = await reencrypt_credentials(session)

    assert rotated == 1
    await session.refresh(profile)
    assert profile.secret_ciphertext != old_ciphertext
    assert decrypt_secret(profile.secret_ciphertext) == "readonly-community"

    monkeypatch.delenv("ENCRYPTION_KEY_OLD")
    assert decrypt_secret(profile.secret_ciphertext) == "readonly-community"


async def test_rotation_requires_old_key(
    session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("ENCRYPTION_KEY_OLD", raising=False)

    with pytest.raises(CredentialConfigurationError, match="ENCRYPTION_KEY_OLD"):
        await reencrypt_credentials(session)


async def test_wrong_old_key_fails_closed(
    session, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_key = Fernet.generate_key().decode()
    monkeypatch.setenv("ENCRYPTION_KEY", old_key)
    monkeypatch.delenv("ENCRYPTION_KEY_OLD", raising=False)
    profile = CredentialProfile(
        name="Wrong key test",
        credential_type="snmp_v2c",
        port=161,
        secret_ciphertext=encrypt_secret("readonly-community"),
    )
    session.add(profile)
    await session.commit()

    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("ENCRYPTION_KEY_OLD", Fernet.generate_key().decode())

    with pytest.raises(CredentialConfigurationError, match="ENCRYPTION_KEY_OLD"):
        await reencrypt_credentials(session)
