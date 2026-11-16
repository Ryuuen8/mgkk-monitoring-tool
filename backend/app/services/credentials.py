import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class CredentialConfigurationError(RuntimeError):
    """Raised when the encryption key is missing or cannot decrypt a secret."""


def _parse_key(name: str, value: str) -> Fernet:
    try:
        return Fernet(value.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise CredentialConfigurationError(f"{name} is not a valid Fernet key") from exc


def _primary_fernet() -> Fernet:
    key = os.getenv("ENCRYPTION_KEY") or os.getenv("CREDENTIAL_ENCRYPTION_KEY")
    if not key:
        raise CredentialConfigurationError(
            "ENCRYPTION_KEY must be configured to use credentials "
            "(CREDENTIAL_ENCRYPTION_KEY is supported for compatibility)"
        )
    return _parse_key("ENCRYPTION_KEY", key)


def _decryptor() -> MultiFernet:
    """Newest key first; old keys allow reads during a rotation window."""
    keys = [_primary_fernet()]
    for value in os.getenv("ENCRYPTION_KEY_OLD", "").split(","):
        value = value.strip()
        if value:
            keys.append(_parse_key("ENCRYPTION_KEY_OLD", value))
    return MultiFernet(keys)


def encrypt_secret(secret: str) -> str:
    return _primary_fernet().encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    try:
        return _decryptor().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, UnicodeEncodeError) as exc:
        raise CredentialConfigurationError(
            "credential secret cannot be decrypted; check the encryption key"
        ) from exc


def reencrypt_secret(ciphertext: str, new_key: str) -> str:
    """Decrypt with the configured old-or-new keys and encrypt with ``new_key``."""
    try:
        plaintext = _decryptor().decrypt(ciphertext.encode("ascii"))
    except (InvalidToken, UnicodeDecodeError, UnicodeEncodeError) as exc:
        raise CredentialConfigurationError(
            "credential secret cannot be decrypted; check ENCRYPTION_KEY_OLD"
        ) from exc
    return _parse_key("new encryption key", new_key).encrypt(plaintext).decode("ascii")
