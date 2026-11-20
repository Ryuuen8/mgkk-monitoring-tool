from app.schemas.audit import AuditLogRead
from app.schemas.common import Page
from app.schemas.credentials import (
    CredentialProfileCreate,
    CredentialProfileRead,
    CredentialProfileRef,
    CredentialProfileUpdate,
)
from app.schemas.device import (
    DeviceCreate,
    DeviceDetail,
    DeviceRead,
    DeviceRef,
    DeviceUpdate,
)
from app.schemas.device_group import (
    DeviceGroupCreate,
    DeviceGroupRead,
    DeviceGroupRef,
    DeviceGroupUpdate,
    GroupMembersUpdate,
)
from app.schemas.discovery import (
    DiscoveryCandidateApprove,
    DiscoveryCandidateIgnore,
    DiscoveryCandidateRead,
    DiscoveryRunRead,
    DiscoverySubnetCreate,
    DiscoverySubnetCredentialRead,
    DiscoverySubnetRead,
    DiscoverySubnetUpdate,
    DiscoverySummary,
)
from app.schemas.interface import (
    BandwidthSummary,
    InterfaceMetrics,
    LinkSpeedOverrideUpdate,
    NetworkInterfaceRead,
)
from app.schemas.metrics import (
    DeviceMetrics,
    DeviceStatusList,
    DeviceStatusRead,
    MetricPoint,
)
from app.schemas.profiles import (
    ProfileFileRead,
    ProfileFileSummary,
    ProfileFileUpdate,
)
from app.schemas.site import SiteCreate, SiteRead, SiteRef, SiteUpdate

__all__ = [
    "AuditLogRead",
    "BandwidthSummary",
    "CredentialProfileCreate",
    "CredentialProfileRead",
    "CredentialProfileRef",
    "CredentialProfileUpdate",
    "DeviceCreate",
    "DeviceDetail",
    "DeviceGroupCreate",
    "DeviceGroupRead",
    "DeviceGroupRef",
    "DeviceGroupUpdate",
    "DeviceMetrics",
    "DeviceRead",
    "DeviceRef",
    "DeviceStatusList",
    "DeviceStatusRead",
    "DeviceUpdate",
    "DiscoveryCandidateApprove",
    "DiscoveryCandidateIgnore",
    "DiscoveryCandidateRead",
    "DiscoveryRunRead",
    "DiscoverySubnetCreate",
    "DiscoverySubnetCredentialRead",
    "DiscoverySubnetRead",
    "DiscoverySubnetUpdate",
    "DiscoverySummary",
    "GroupMembersUpdate",
    "InterfaceMetrics",
    "LinkSpeedOverrideUpdate",
    "MetricPoint",
    "NetworkInterfaceRead",
    "Page",
    "ProfileFileRead",
    "ProfileFileSummary",
    "ProfileFileUpdate",
    "SiteCreate",
    "SiteRead",
    "SiteRef",
    "SiteUpdate",
]
