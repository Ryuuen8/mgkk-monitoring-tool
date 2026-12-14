import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app import standalone
from app.api.routes import v1
from app.models import Device, DeviceCheckType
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


async def test_standalone_status_uses_recent_database_check(monkeypatch) -> None:
    now = datetime.now(UTC)

    def device(name: str, seen_at: datetime | None) -> Device:
        return Device(
            public_id=uuid4(),
            name=name,
            is_active=True,
            check_type=DeviceCheckType.PING_ONLY,
            last_seen_at=seen_at,
            poll_interval_seconds=60,
            ping_count=5,
            ping_timeout_seconds=2,
        )

    online = device("online", now - timedelta(seconds=10))
    stale = device("stale", now - timedelta(minutes=10))
    never_seen = device("never-seen", None)
    monkeypatch.setattr(v1.prometheus, "metrics_unavailable", lambda: True)

    class DeviceSession:
        async def scalars(self, _query):
            return [online, stale, never_seen]

    statuses = await v1.list_device_status(DeviceSession())
    status_by_id = {status.device_id: status for status in statuses}

    assert status_by_id[online.public_id].up is True
    assert status_by_id[stale.public_id].up is False
    assert status_by_id[never_seen.public_id].up is False
    assert status_by_id[online.public_id].latency_ms is None
    assert (await v1._device_status(online)).up is True
