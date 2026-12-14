import os

from app import standalone
from app.services.credentials import decrypt_secret, encrypt_secret
from cryptography.fernet import Fernet


def test_standalone_creates_and_reuses_credential_key(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.delenv("ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("CREDENTIAL_ENCRYPTION_KEY", raising=False)
    monkeypatch.setenv("MGKK_DATA_DIR", str(tmp_path))

    standalone.configure_encryption_key()
    key = standalone.data_dir() / "credential.key"
    encrypted = encrypt_secret("student-device-password")

    monkeypatch.delenv("ENCRYPTION_KEY")
    standalone.configure_encryption_key()

    assert key.read_text(encoding="ascii") == os.environ["ENCRYPTION_KEY"]
    assert decrypt_secret(encrypted) == "student-device-password"


def test_standalone_preserves_configured_credential_key(
    monkeypatch, tmp_path
) -> None:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("ENCRYPTION_KEY", key)
    monkeypatch.setenv("MGKK_DATA_DIR", str(tmp_path))

    standalone.configure_encryption_key()

    assert os.environ["ENCRYPTION_KEY"] == key
    assert not (tmp_path / "credential.key").exists()
