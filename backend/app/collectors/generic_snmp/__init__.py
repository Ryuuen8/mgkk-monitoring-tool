"""Generic MIB collectors shared by standard-SNMP and MikroTik devices."""

from app.collectors.generic_snmp.collector import (
    GenericSNMPCollector,
    is_ram_storage,
    probe_identity,
)

__all__ = ["GenericSNMPCollector", "is_ram_storage", "probe_identity"]
