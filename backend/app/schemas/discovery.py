"""Discovery subnet, run, and review-queue schemas."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.models.enums import CollectorType, DeviceCheckType, DeviceType
from app.schemas.common import ORMModel, Timestamps
from app.schemas.credentials import CredentialProfileRef
from app.schemas.site import SiteRef
from app.services.discovery import DiscoveryError, parse_discovery_cidr


def _text(value: Any) -> Any:
    return None if value is None else str(value)


class DiscoverySubnetCreate(BaseModel):
    site_id: int
    cidr: str
    enabled: bool = True
    scan_interval_seconds: int = Field(default=3600, ge=60, le=604800)
    ping_rate_pps: int = Field(default=50, ge=1, le=1000)
    snmp_rate_pps: int = Field(default=10, ge=1, le=1000)
    ping_timeout_ms: int = Field(default=1000, ge=100, le=30000)
    snmp_timeout_seconds: float = Field(default=2.0, ge=0.2, le=30)
    credential_profile_ids: list[int] = Field(min_length=1, max_length=8)

    @field_validator("cidr")
    @classmethod
    def _cidr(cls, value: str) -> str:
        try:
            return str(parse_discovery_cidr(value))
        except DiscoveryError as exc:
            raise ValueError(str(exc)) from None

    @field_validator("credential_profile_ids")
    @classmethod
    def _unique_credentials(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise ValueError("credential profile ids must be unique")
        return value


class DiscoverySubnetUpdate(BaseModel):
    """All fields optional; apply with model_dump(exclude_unset=True)."""

    enabled: bool | None = None
    scan_interval_seconds: int | None = Field(default=None, ge=60, le=604800)
    ping_rate_pps: int | None = Field(default=None, ge=1, le=1000)
    snmp_rate_pps: int | None = Field(default=None, ge=1, le=1000)
    ping_timeout_ms: int | None = Field(default=None, ge=100, le=30000)
    snmp_timeout_seconds: float | None = Field(default=None, ge=0.2, le=30)
    credential_profile_ids: list[int] | None = Field(
        default=None, min_length=1, max_length=8
    )

    @field_validator("credential_profile_ids")
    @classmethod
    def _unique_credentials(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("credential profile ids must be unique")
        return value


class DiscoverySubnetCredentialRead(ORMModel):
    credential_profile_id: int
    priority: int
    credential_profile: CredentialProfileRef


class DiscoverySubnetRead(Timestamps):
    id: int
    site: SiteRef
    cidr: str
    enabled: bool
    scan_interval_seconds: int
    ping_rate_pps: int
    snmp_rate_pps: int
    ping_timeout_ms: int
    snmp_timeout_seconds: float
    created_by: str | None
    credentials: list[DiscoverySubnetCredentialRead]

    @field_validator("cidr", mode="before")
    @classmethod
    def _cidr_text(cls, value: Any) -> Any:
        return _text(value)


class DiscoveryRunRead(ORMModel):
    id: int
    subnet_id: int | None
    site_id: int
    cidr: str
    status: str
    requested_by: str | None
    total_hosts: int
    responsive_hosts: int
    snmp_hosts: int
    candidate_count: int
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime

    @field_validator("cidr", mode="before")
    @classmethod
    def _cidr_text(cls, value: Any) -> Any:
        return _text(value)


class DiscoveryCandidateRead(ORMModel):
    id: int
    site_id: int
    site: SiteRef
    ip_address: str
    mac: str | None
    sys_name: str | None
    sys_descr: str | None
    sys_object_id: str | None
    vendor: str | None
    model: str | None
    serial_number: str | None
    os_family: str | None
    os_version: str | None
    device_type: str | None
    detected_profile: str | None
    profile_matched: bool
    credential_profile_id: int | None
    credential_profile: CredentialProfileRef | None
    state: str
    device_id: int | None
    first_seen_at: datetime
    last_seen_at: datetime
    reviewed_by: str | None
    reviewed_at: datetime | None
    note: str | None
    created_at: datetime

    @field_validator("ip_address", "mac", mode="before")
    @classmethod
    def _identity_text(cls, value: Any) -> Any:
        return _text(value)


class DiscoveryCandidateApprove(BaseModel):
    """Operator overrides for the reviewed device; identity comes from the scan."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    hostname: str | None = Field(default=None, max_length=255)
    device_type: DeviceType | None = None
    check_type: DeviceCheckType | None = None
    collector: CollectorType | None = None
    credential_profile_id: int | None = None
    ssh_credential_profile_id: int | None = None
    profile: str | None = Field(default=None, max_length=64)
    poll_interval_seconds: int | None = Field(default=None, ge=10, le=3600)
    tags: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None
    note: str | None = None

    @field_validator("name", "profile")
    @classmethod
    def _clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class DiscoveryCandidateIgnore(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class DiscoverySummary(BaseModel):
    subnets: int
    pending: int
    needs_profile: int
    approved: int
    ignored: int
    duplicate: int
    active_runs: int
    latest_run: DiscoveryRunRead | None = None
