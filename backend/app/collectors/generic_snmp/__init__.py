"""Generic MIB collectors shared by standard-SNMP and MikroTik devices."""

from app.collectors.generic_snmp.collector import (
    DeviceIdentity,
    GenericSNMPCollector,
    is_ram_storage,
    probe_identity,
    probe_identity_details,
)

__all__ = [
    "DeviceIdentity",
    "GenericSNMPCollector",
    "is_ram_storage",
    "probe_identity",
    "probe_identity_details",
]
