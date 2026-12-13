from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    IPvAnyAddress,
    field_serializer,
    field_validator,
)

from app.models.enums import DeviceCheckType, DeviceType, OsFamily
from app.schemas.device import normalize_mac
from app.schemas.metrics import MetricPoint

CollectorV1 = Literal["generic_snmp", "mikrotik", "cisco"]


class SiteV1Read(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID = Field(validation_alias="public_id")
    code: str
    name: str
    address: str | None
    timezone: str
    notes: str | None
    created_at: datetime
    updated_at: datetime


class DeviceGroupV1Read(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID = Field(validation_alias="public_id")
    name: str
    description: str | None
    created_at: datetime
    updated_at: datetime


class DeviceV1Create(BaseModel):
    site_id: UUID
    name: str = Field(min_length=1, max_length=120)
    ip_address: IPvAnyAddress
    mac_address: str | None = None
    collector: CollectorV1 = "generic_snmp"
    device_type: DeviceType = DeviceType.OTHER
    check_type: DeviceCheckType = DeviceCheckType.PING_ONLY
    credential_profile_id: int | None = None
    ssh_credential_profile_id: int | None = None
    vendor: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=120)
    os_family: OsFamily | None = None
    os_version: str | None = Field(default=None, max_length=64)
    serial_number: str | None = Field(default=None, max_length=120)
    profile: str | None = Field(default=None, max_length=64)
    ping_count: int = Field(default=5, ge=1, le=20)
    ping_timeout_seconds: float = Field(default=2.0, ge=0.1, le=30)
    parent_device_id: UUID | None = None
    active: bool = True

    @field_validator("mac_address")
    @classmethod
    def validate_mac(cls, value: str | None) -> str | None:
        return normalize_mac(value)

    @field_validator("profile")
    @classmethod
    def clean_profile(cls, value: str | None) -> str | None:
        if not value:
            return None
        return value.strip() or None

    @field_serializer("ip_address")
    def serialize_ip(self, value: IPvAnyAddress) -> str:
        return str(value)


class DeviceV1Update(BaseModel):
    site_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    ip_address: IPvAnyAddress | None = None
    mac_address: str | None = None
    collector: CollectorV1 | None = None
    device_type: DeviceType | None = None
    check_type: DeviceCheckType | None = None
    credential_profile_id: int | None = None
    ssh_credential_profile_id: int | None = None
    vendor: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=120)
    os_family: OsFamily | None = None
    os_version: str | None = Field(default=None, max_length=64)
    serial_number: str | None = Field(default=None, max_length=120)
    profile: str | None = Field(default=None, max_length=64)
    ping_count: int | None = Field(default=None, ge=1, le=20)
    ping_timeout_seconds: float | None = Field(default=None, ge=0.1, le=30)
    parent_device_id: UUID | None = None
    active: bool | None = None

    @field_validator("mac_address")
    @classmethod
    def validate_mac(cls, value: str | None) -> str | None:
        return normalize_mac(value)

    @field_validator("profile")
    @classmethod
    def clean_profile(cls, value: str | None) -> str | None:
        if not value:
            return None
        return value.strip() or None

    @field_serializer("ip_address")
    def serialize_ip(self, value: IPvAnyAddress | None) -> str | None:
        return str(value) if value is not None else None


class DeviceV1Read(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    site_id: UUID
    name: str
    ip_address: str
    mac_address: str | None
    collector: CollectorV1
    device_type: DeviceType
    check_type: DeviceCheckType
    credential_profile_id: int | None
    ssh_credential_profile_id: int | None
    vendor: str | None
    model: str | None
    os_family: OsFamily | None
    os_version: str | None
    serial_number: str | None
    profile: str | None
    profile_pinned: bool
    basic_metrics_only: bool
    ping_count: int
    ping_timeout_seconds: float
    parent_device_id: UUID | None
    parent_name: str | None
    active: bool
    cpu_usage_percent: float | None
    memory_total_bytes: int | None
    memory_used_bytes: int | None
    disk_total_bytes: int | None
    disk_used_bytes: int | None
    temperature_celsius: float | None
    voltage_volts: float | None
    fan_speed_rpm: float | None
    fans_ok: bool | None
    power_supplies_ok: bool | None
    power_supplies_total: int | None
    power_supplies_failed: int | None
    uptime_seconds: int | None
    dhcp_lease_count: int | None
    arp_entry_count: int | None
    created_at: datetime
    updated_at: datetime


class DeviceMetricSeries(BaseModel):
    device_id: UUID
    latency: list[MetricPoint]
    packet_loss_percent: list[MetricPoint]


class DeviceHealthSeries(BaseModel):
    device_id: UUID
    range_seconds: int
    step_seconds: int
    cpu_usage_percent: list[MetricPoint]
    memory_utilization_percent: list[MetricPoint]
    temperature_celsius: list[MetricPoint]


class DeviceV1Status(BaseModel):
    device_id: UUID
    name: str
    up: bool | None
    latency_ms: float | None
    packet_loss_percent: float | None
    last_seen_at: datetime | None


class DeviceHostSensor(BaseModel):
    hardware: str
    sensor: str
    value_celsius: float


class DeviceHostMetrics(BaseModel):
    """LibreHardwareMonitor readings for a device that is also this host."""

    available: bool
    hostname: str | None = None
    cpu_temperature_celsius: float | None = None
    cpu_hardware: str | None = None
    cpu_sensor: str | None = None
    reader_ok: bool | None = None
    last_read_at: datetime | None = None
    sensors: list[DeviceHostSensor] = Field(default_factory=list)
    range_seconds: int | None = None
    step_seconds: int | None = None
    cpu_history: list[MetricPoint] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    detail: str


class NeighborV1Read(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    protocol: str
    local_interface: str
    remote_device: str | None
    remote_interface: str | None
    remote_platform: str | None
    remote_address: str | None
    remote_mac: str | None
    capabilities: str | None
    first_seen_at: datetime
    last_seen_at: datetime


class InterfaceAttachmentV1Read(BaseModel):
    """What sits on the far side of one local interface.

    Discovered neighbours win; a learned MAC address is only reported when no
    neighbour is known for that interface.
    """

    kind: Literal["neighbor", "mac"]
    protocol: str | None = None
    remote_name: str | None = None
    remote_interface: str | None = None
    remote_platform: str | None = None
    remote_address: str | None = None
    mac: str | None = None
    vlan_id: int | None = None
    last_seen_at: datetime | None = None


class InterfaceConnectivityV1Read(BaseModel):
    interface_id: int
    name: str
    description: str | None
    admin_status: int | None
    oper_status: int | None
    speed_bps: int | None
    speed_override_bps: int | None
    attachments: list[InterfaceAttachmentV1Read]


class TopologyNodeV1Read(BaseModel):
    device_id: UUID
    name: str
    hostname: str | None = None
    site: str
    device_type: DeviceType
    up: bool | None
    last_seen_at: datetime | None


class TopologyLinkV1Read(BaseModel):
    id: int
    source_device_id: UUID
    source_interface: str | None
    target_device_id: UUID | None
    target_interface: str | None
    target_name: str | None
    target_address: str | None
    target_platform: str | None
    protocol: str
    status: str
    utilization_percent: float | None
    last_seen_at: datetime


class TopologyV1Read(BaseModel):
    nodes: list[TopologyNodeV1Read]
    links: list[TopologyLinkV1Read]
    # False when Prometheus is unreachable; the DB-backed map is still usable.
    metrics_available: bool
    generated_at: datetime
