"""Profile coverage responses and admin-managed profile file payloads."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class ProfileCoverageDevice(BaseModel):
    device_id: UUID
    name: str
    site_code: str
    profile: str | None
    profile_pinned: bool
    basic_metrics_only: bool


class ProfileCoverageEntry(BaseModel):
    name: str
    known: bool
    device_count: int
    devices: list[ProfileCoverageDevice]


class ProfileCoverageRead(BaseModel):
    profiles: list[ProfileCoverageEntry]
    unassigned: list[ProfileCoverageDevice]
    basic_metrics_only: list[ProfileCoverageDevice]


class ProfileFileSummary(BaseModel):
    name: str
    size_bytes: int
    updated_at: datetime


class ProfileFileRead(ProfileFileSummary):
    content: str


class ProfileFileUpdate(BaseModel):
    content: str = Field(min_length=1)
