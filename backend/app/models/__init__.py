"""Import every model here so Base.metadata (and Alembic) sees all tables."""

from app.models.alerting import AlertEvent, AlertSilence, MaintenanceWindow
from app.models.audit import AuditLog
from app.models.credentials import (
    CredentialProfile,
    CredentialType,
    SnmpAuthProtocol,
    SnmpPrivacyProtocol,
)
from app.models.device import Device
from app.models.device_group import DeviceGroup, device_group_members
from app.models.device_neighbor import DeviceNeighbor
from app.models.device_snapshot import DeviceSnapshot
from app.models.discovery import (
    DISCOVERY_CANDIDATE_STATES,
    DISCOVERY_RUN_STATUSES,
    DiscoveryCandidate,
    DiscoveryRun,
    DiscoverySubnet,
    DiscoverySubnetCredential,
    candidate_identity,
)
from app.models.enums import (
    CollectorType,
    DeviceCheckType,
    DeviceType,
    OsFamily,
)
from app.models.interface import NetworkInterface
from app.models.layer2 import MacEntry, StpBridge, StpPort, Vlan, VlanPort
from app.models.routeros_snapshot import RouterOSSnapshot
from app.models.routing import (
    ROUTING_NEIGHBOR_PROTOCOLS,
    RoutingNeighbor,
    RoutingRoute,
    RoutingSnapshot,
)
from app.models.site import Site
from app.models.syslog import SyslogEvent
from app.models.topology import (
    TOPOLOGY_LINK_STATUSES,
    DeviceCollectionState,
    TopologyLink,
)

__all__ = [
    "DISCOVERY_CANDIDATE_STATES",
    "DISCOVERY_RUN_STATUSES",
    "ROUTING_NEIGHBOR_PROTOCOLS",
    "TOPOLOGY_LINK_STATUSES",
    "AlertEvent",
    "AlertSilence",
    "AuditLog",
    "CollectorType",
    "CredentialProfile",
    "CredentialType",
    "Device",
    "DeviceCheckType",
    "DeviceCollectionState",
    "DeviceGroup",
    "DeviceNeighbor",
    "DeviceSnapshot",
    "DeviceType",
    "DiscoveryCandidate",
    "DiscoveryRun",
    "DiscoverySubnet",
    "DiscoverySubnetCredential",
    "MacEntry",
    "MaintenanceWindow",
    "NetworkInterface",
    "OsFamily",
    "RouterOSSnapshot",
    "RoutingNeighbor",
    "RoutingRoute",
    "RoutingSnapshot",
    "Site",
    "SnmpAuthProtocol",
    "SnmpPrivacyProtocol",
    "StpBridge",
    "StpPort",
    "SyslogEvent",
    "TopologyLink",
    "Vlan",
    "VlanPort",
    "candidate_identity",
    "device_group_members",
]
