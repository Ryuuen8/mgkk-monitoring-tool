"""Validated on-disk device profile format.

Profiles are declarative metadata for now: the metric entries describe what an
engine should collect, but step A only uses the match rules, flags, and file
structure.  The schema is deliberately strict so a typo in a vendor file fails
at startup instead of silently collecting nothing.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

BASELINE_PROFILE = "generic-snmp"

_PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_COLLECTOR_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_METRIC_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_LABEL_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_SYMBOL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*(?:::[A-Za-z0-9-]+)?$")
_OID_RE = re.compile(r"^\.?\d+(?:\.\d+)*\.?$")

FlagValue = bool | int | float | str
MetricKind = Literal["counter", "gauge"]
MetricScope = Literal["system", "interface", "health", "aux"]
ProfileDeviceType = Literal[
    "router",
    "switch",
    "firewall",
    "server",
    "access_point",
    "other",
]
ProfileOsFamily = Literal[
    "routeros",
    "ios",
    "iosxe",
    "nxos",
    "linux",
    "other",
]
MetricAggregate = Literal[
    "first",
    "sum",
    "max",
    "min",
    "mean",
    "count",
    "count_present",
    "count_failed",
    "ok",
]


def is_dotted_oid(value: str) -> bool:
    return bool(_OID_RE.fullmatch(value.strip()))


def normalize_oid(value: str) -> str:
    normalized = value.strip()
    normalized = normalized.removeprefix(".")
    normalized = normalized.removesuffix(".")
    if not is_dotted_oid(value) or not normalized:
        raise ValueError("must be a dotted object identifier")
    return normalized


class ProfileMatch(BaseModel):
    """Identity rules for a profile; aliases match the documented YAML keys."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    sys_object_id_prefix: str | None = Field(
        default=None, alias="sysObjectID_prefix"
    )
    sys_descr_regex: str | None = Field(default=None, alias="sysDescr_regex")
    entity_model_regex: str | None = Field(
        default=None, alias="entityModel_regex"
    )

    @field_validator("sys_object_id_prefix")
    @classmethod
    def _normalize_prefix(cls, value: str | None) -> str | None:
        return normalize_oid(value) if value is not None else None

    @field_validator("sys_descr_regex", "entity_model_regex")
    @classmethod
    def _compile_regex(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"invalid regular expression: {exc}") from None
        return value

    @property
    def has_rules(self) -> bool:
        return (
            self.sys_object_id_prefix is not None
            or self.sys_descr_regex is not None
            or self.entity_model_regex is not None
        )


class ProfileThresholds(BaseModel):
    """Alert thresholds applied to a device by its profile.

    Every field is optional so a vendor profile can override only the limits it
    documents; the loader fills the rest from the parent profile and the
    built-in defaults.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    latency_ms: float | None = Field(default=None, gt=0, le=600_000)
    packet_loss_percent: float | None = Field(default=None, ge=0, le=100)
    cpu_percent: float | None = Field(default=None, ge=0, le=100)
    memory_percent: float | None = Field(default=None, gt=0, le=100)
    temperature_celsius: float | None = Field(default=None, ge=-100, le=300)
    utilization_ratio: float | None = Field(default=None, gt=0, le=1)
    traffic_drop_ratio: float | None = Field(default=None, ge=0, lt=1)


DEFAULT_THRESHOLDS: Mapping[str, float] = {
    "latency_ms": 150.0,
    "packet_loss_percent": 5.0,
    "cpu_percent": 85.0,
    "memory_percent": 90.0,
    "temperature_celsius": 70.0,
    "utilization_ratio": 0.8,
    "traffic_drop_ratio": 0.05,
}


class ProfileSSH(BaseModel):
    """Opt-in, read-only SSH collection for data SNMP cannot provide."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    commands: list[str] = Field(default_factory=list, max_length=16)
    max_sessions: int = Field(default=1, ge=1, le=4)

    @field_validator("commands")
    @classmethod
    def _commands(cls, value: list[str]) -> list[str]:
        for command in value:
            if not command.strip() or "\n" in command or "\r" in command:
                raise ValueError("commands must be single-line, non-empty strings")
        return value


class ProfileMetric(BaseModel):
    model_config = ConfigDict(
        extra="forbid", populate_by_name=True, allow_inf_nan=False
    )

    mib: str = Field(min_length=1, max_length=64)
    object_name: str = Field(alias="object", min_length=1, max_length=255)
    oid: str | None = None
    unit: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    scale: float = Field(default=1.0, gt=0)
    kind: MetricKind = "gauge"
    scope: MetricScope = "health"
    table: bool = False
    aggregate: MetricAggregate = "first"
    ok_values: list[int] = Field(default_factory=list)
    absent_values: list[int] = Field(default_factory=list)
    fallbacks: list[str] = Field(default_factory=list)
    multiply_by: str | None = None
    filter_metric: str | None = None
    filter_values: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    operation: Literal["sum", "difference"] | None = None
    export: bool = True

    @field_validator("object_name")
    @classmethod
    def _object_name_or_oid(cls, value: str) -> str:
        if not (_SYMBOL_RE.fullmatch(value) or is_dotted_oid(value)):
            raise ValueError(
                "must be a symbolic object name (IF-MIB::ifHCInOctets) "
                "or a dotted object identifier"
            )
        return value

    @field_validator("oid")
    @classmethod
    def _normalize_oid(cls, value: str | None) -> str | None:
        return normalize_oid(value) if value is not None else None

    @field_validator("fallbacks")
    @classmethod
    def _normalize_fallbacks(cls, value: list[str]) -> list[str]:
        return [normalize_oid(item) for item in value]

    @field_validator("multiply_by", "filter_metric")
    @classmethod
    def _metric_reference(cls, value: str | None) -> str | None:
        if value is not None and not _METRIC_KEY_RE.fullmatch(value):
            raise ValueError("must reference a snake_case metric key")
        return value

    @field_validator("label")
    @classmethod
    def _metric_label(cls, value: str) -> str:
        if not _LABEL_RE.fullmatch(value):
            raise ValueError("must be a valid Prometheus metric name")
        return value

    @model_validator(mode="after")
    def _check_derived(self) -> "ProfileMetric":
        if bool(self.sources) != (self.operation is not None):
            raise ValueError("sources and operation must be used together")
        if self.operation is not None and len(self.sources) < 2:
            raise ValueError("a derived metric needs at least two sources")
        return self


class DeviceProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    name: str = Field(min_length=1, max_length=64)
    inherits: str | None = None
    match: ProfileMatch = Field(default_factory=ProfileMatch)
    collector: str = "snmp"
    vendor: str | None = Field(default=None, max_length=64)
    device_type: ProfileDeviceType | None = None
    os_family: ProfileOsFamily | None = None
    metrics: dict[str, ProfileMetric] = Field(default_factory=dict)
    thresholds: ProfileThresholds = Field(default_factory=ProfileThresholds)
    flags: dict[str, FlagValue] = Field(default_factory=dict)
    ssh: ProfileSSH = Field(default_factory=ProfileSSH)

    @field_validator("name")
    @classmethod
    def _profile_name(cls, value: str) -> str:
        if not _PROFILE_NAME_RE.fullmatch(value):
            raise ValueError(
                "must be lowercase and contain only letters, digits, '.', '_' or '-'"
            )
        return value

    @field_validator("vendor")
    @classmethod
    def _vendor_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("must not be empty")
        return normalized

    @field_validator("collector")
    @classmethod
    def _collector_name(cls, value: str) -> str:
        if not _COLLECTOR_RE.fullmatch(value):
            raise ValueError(
                "must be lowercase and contain only letters, digits, '_' or '-'"
            )
        return value

    @field_validator("inherits")
    @classmethod
    def _parent_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _PROFILE_NAME_RE.fullmatch(value):
            raise ValueError(
                "must be lowercase and contain only letters, digits, '.', '_' or '-'"
            )
        return value

    @field_validator("metrics")
    @classmethod
    def _metric_keys(
        cls, value: dict[str, ProfileMetric]
    ) -> dict[str, ProfileMetric]:
        for key in value:
            if not _METRIC_KEY_RE.fullmatch(key):
                raise ValueError(
                    f"metric key {key!r} must be lowercase snake_case"
                )
        return value

    @field_validator("flags")
    @classmethod
    def _flag_names(cls, value: dict[str, FlagValue]) -> dict[str, FlagValue]:
        for key in value:
            if not _METRIC_KEY_RE.fullmatch(key):
                raise ValueError(f"flag name {key!r} must be lowercase snake_case")
        return value

    @model_validator(mode="after")
    def _baseline_needs_no_match(self) -> "DeviceProfile":
        if self.name == BASELINE_PROFILE and self.inherits is not None:
            raise ValueError("the baseline profile must not inherit another profile")
        return self


@dataclass(frozen=True)
class ResolvedProfile:
    """A profile after inheritance has been merged."""

    name: str
    source: str
    inherits: str | None
    match: ProfileMatch
    collector: str
    vendor: str | None
    device_type: ProfileDeviceType | None
    os_family: ProfileOsFamily | None
    metrics: Mapping[str, ProfileMetric]
    thresholds: Mapping[str, float]
    flags: Mapping[str, FlagValue]
    ssh: ProfileSSH

    @property
    def is_baseline(self) -> bool:
        return self.name == BASELINE_PROFILE

    @property
    def routing(self) -> bool:
        return bool(self.flags.get("routing", False))

    @property
    def switching(self) -> bool:
        return bool(self.flags.get("switching", False))

    @property
    def per_vlan_walk(self) -> bool:
        return bool(self.flags.get("per_vlan_walk", False))

    def scalar_flag(self, name: str, default: float) -> float:
        value = self.flags.get(name, default)
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
