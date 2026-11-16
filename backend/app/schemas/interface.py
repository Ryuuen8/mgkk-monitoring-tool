from datetime import datetime
from enum import IntEnum
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import Timestamps
from app.schemas.metrics import MetricPoint


class NetworkInterfaceRead(Timestamps):
    id: int
    device_id: int
    if_index: int
    name: str
    description: str | None
    admin_status: int | None
    oper_status: int | None
    speed_bps: int | None
    speed_override_bps: int | None
    last_in_errors: int | None = None
    last_out_errors: int | None = None
    last_crc_errors: int | None = None
    last_in_discards: int | None = None
    last_out_discards: int | None = None
    last_polled_at: datetime | None


class BandwidthRangeHours(IntEnum):
    day = 24
    week = 168
    month = 720


class LinkSpeedOverrideUpdate(BaseModel):
    speed_override_bps: int | None = Field(default=None, gt=0)


class BandwidthSummary(BaseModel):
    current_in_bits_per_second: float | None
    current_out_bits_per_second: float | None
    peak_in_bits_per_second: float | None
    peak_out_bits_per_second: float | None
    current_in_utilization_percent: float | None = None
    current_out_utilization_percent: float | None = None


class InterfaceSummaryRead(BaseModel):
    interface_id: int
    interface_name: str
    current_in_bits_per_second: float | None
    current_out_bits_per_second: float | None
    in_utilization_percent: float | None
    out_utilization_percent: float | None


class InterfaceMetrics(BaseModel):
    interface_id: int
    interface_name: str
    range_seconds: int
    step_seconds: int
    summary: BandwidthSummary
    in_bits_per_second: list[MetricPoint]
    out_bits_per_second: list[MetricPoint]
    in_errors_per_second: list[MetricPoint]
    out_errors_per_second: list[MetricPoint]
    crc_errors_per_second: list[MetricPoint]
    in_discards_per_second: list[MetricPoint]
    out_discards_per_second: list[MetricPoint]
    in_utilization_percent: list[MetricPoint]
    out_utilization_percent: list[MetricPoint]


class DeviceBandwidth(BaseModel):
    device_id: UUID
    range_seconds: int
    step_seconds: int
    summary: BandwidthSummary
    in_bits_per_second: list[MetricPoint]
    out_bits_per_second: list[MetricPoint]
    in_utilization_percent: list[MetricPoint]
    out_utilization_percent: list[MetricPoint]
