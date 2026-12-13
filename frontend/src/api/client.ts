import createClient from "openapi-fetch";
import { getAccessToken } from "../auth/token";
import type { components, paths } from "./schema";

/** Typed client generated from the FastAPI OpenAPI document. */
export const api = createClient<paths>({
  baseUrl: (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "",
});

api.use({
  onRequest({ request }) {
    const token = getAccessToken();
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
});

export type DeviceDetail = components["schemas"]["DeviceDetail"];
export type DeviceRead = components["schemas"]["DeviceRead"];
export type DeviceStatus = components["schemas"]["DeviceStatusRead"];
export type DeviceMetrics = components["schemas"]["DeviceMetrics"];
export type DeviceType = components["schemas"]["DeviceType"];
export type OsFamily = components["schemas"]["OsFamily"];
export type CheckType = components["schemas"]["DeviceCheckType"];
export type CollectorType = components["schemas"]["CollectorType"];
export type CredentialType = components["schemas"]["CredentialType"];
export type CredentialProfile =
  components["schemas"]["CredentialProfileRead"];
export type SnmpAuthProtocol = components["schemas"]["SnmpAuthProtocol"];
export type SnmpPrivacyProtocol = components["schemas"]["SnmpPrivacyProtocol"];
export type DeviceCreate = components["schemas"]["DeviceCreate"];
export type DeviceUpdate = components["schemas"]["DeviceUpdate"];
export type Site = components["schemas"]["SiteRead"];
export type SitesPage = components["schemas"]["Page_SiteRead_"];
export type SiteV1 = components["schemas"]["SiteV1Read"];
export type DeviceGroup = components["schemas"]["DeviceGroupRead"];
export type MetricPoint = components["schemas"]["MetricPoint"];
export type DeviceV1 = components["schemas"]["DeviceV1Read"];
export type DeviceV1Create = components["schemas"]["DeviceV1Create"];
export type DeviceV1Update = components["schemas"]["DeviceV1Update"];
export type DeviceV1Status = components["schemas"]["DeviceV1Status"];
export type DeviceHostMetrics = components["schemas"]["DeviceHostMetrics"];
export type DeviceMetricSeries = components["schemas"]["DeviceMetricSeries"];
export type DeviceHealthSeries = components["schemas"]["DeviceHealthSeries"];
export type CollectorV1 = components["schemas"]["DeviceV1Read"]["collector"];
export type InterfaceMetrics = components["schemas"]["InterfaceMetrics"];
export type InterfaceSummary = components["schemas"]["InterfaceSummaryRead"];
export type BandwidthRangeHours =
  components["schemas"]["BandwidthRangeHours"];
export type BandwidthSummary = components["schemas"]["BandwidthSummary"];
export type DeviceBandwidth = components["schemas"]["DeviceBandwidth"];
export type NetworkInterface = components["schemas"]["NetworkInterfaceRead"];
export type InterfaceConnectivity =
  components["schemas"]["InterfaceConnectivityV1Read"];
export type InterfaceAttachment =
  components["schemas"]["InterfaceAttachmentV1Read"];
export type AlertEvent = components["schemas"]["AlertEventRead"];
export type MaintenanceWindow = components["schemas"]["MaintenanceWindowRead"];
export type MaintenanceWindowCreate =
  components["schemas"]["MaintenanceWindowCreate"];
export type SyslogEvent = components["schemas"]["SyslogEventRead"];
export type DeviceGroupV1 = components["schemas"]["DeviceGroupV1Read"];
export type ProfileCoverage = components["schemas"]["ProfileCoverageRead"];
export type AuditLogEntry = components["schemas"]["AuditLogRead"];
export type ProfileFileSummary = components["schemas"]["ProfileFileSummary"];
export type ProfileFileRead = components["schemas"]["ProfileFileRead"];
export type Topology = components["schemas"]["TopologyV1Read"];
export type TopologyNode = components["schemas"]["TopologyNodeV1Read"];
export type TopologyLink = components["schemas"]["TopologyLinkV1Read"];
export type TopologyMetrics = Pick<Topology, "metrics_available" | "generated_at">;
export type DiscoverySubnet = components["schemas"]["DiscoverySubnetRead"];
export type DiscoveryRun = components["schemas"]["DiscoveryRunRead"];
export type DiscoveryCandidate = components["schemas"]["DiscoveryCandidateRead"];
export type DiscoverySummary = components["schemas"]["DiscoverySummary"];
export type DiscoverySubnetsPage =
  components["schemas"]["Page_DiscoverySubnetRead_"];
export type DiscoveryRunsPage =
  components["schemas"]["Page_DiscoveryRunRead_"];
export type DiscoveryCandidatesPage =
  components["schemas"]["Page_DiscoveryCandidateRead_"];

export type DeviceMetricResponse = {
  metric_key: string;
  unit: string;
  step_seconds: number;
  range_seconds: number;
  current: number | null;
  points: MetricPoint[];
};

export const DEVICE_TYPES: DeviceType[] = [
  "router",
  "switch",
  "firewall",
  "server",
  "access_point",
  "other",
];

export const CHECK_TYPES: CheckType[] = [
  "ping_only",
  "snmp",
  "routeros_api",
  "restconf",
];

export const OS_FAMILIES: OsFamily[] = [
  "routeros",
  "ios",
  "iosxe",
  "nxos",
  "linux",
  "other",
];

export function formatOsFamily(family: OsFamily | null | undefined): string {
  switch (family) {
    case "routeros":
      return "RouterOS";
    case "ios":
      return "Cisco IOS";
    case "iosxe":
      return "Cisco IOS-XE";
    case "nxos":
      return "Cisco NX-OS";
    case "linux":
      return "Linux";
    case "other":
      return "Other";
    default:
      return "Not recorded";
  }
}

/** Turn a FastAPI error body (or anything else) into a readable message. */
export function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === "object" && error !== null && "detail" in error) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((item) => {
          if (typeof item === "object" && item !== null && "msg" in item) {
            return String((item as { msg: unknown }).msg);
          }
          return String(item);
        })
        .join("; ");
    }
  }
  return "Request failed. Check that the API is running.";
}

export function formatDeviceType(type: DeviceType): string {
  return type === "access_point"
    ? "Access point"
    : type.charAt(0).toUpperCase() + type.slice(1);
}

export function formatCollector(type: string): string {
  switch (type) {
    case "generic_snmp":
      return "Generic SNMP";
    case "mikrotik":
      return "MikroTik";
    case "cisco":
      return "Cisco";
    default:
      return type;
  }
}

export function formatCheckType(type: CheckType | undefined): string {
  switch (type) {
    case "ping_only":
      return "Ping only";
    case "snmp":
      return "SNMP";
    case "routeros_api":
      return "RouterOS API";
    case "restconf":
      return "RESTCONF";
    default:
      return "Ping only";
  }
}

export function formatTimestamp(value: string | null | undefined): string {
  if (!value) return "Never";
  return new Date(value).toLocaleString();
}

export function formatLatency(value: number | null | undefined): string {
  return value == null ? "—" : `${value.toFixed(1)} ms`;
}

export function formatLoss(value: number | null | undefined): string {
  return value == null ? "—" : `${(value * 100).toFixed(0)}%`;
}

/** Only ICMP ping checks produce real packet-loss data. */
export function showsPacketLoss(checkType: CheckType | null | undefined): boolean {
  return checkType === "ping_only";
}

/** Prefer the Up interface carrying traffic, then an Up Wi-Fi adapter. */
export function autoBandwidthInterface<
  T extends Pick<
    NetworkInterface,
    "id" | "name" | "description" | "oper_status"
  >,
>(
  interfaces: readonly T[],
  trafficById: ReadonlyMap<number, number> = new Map(),
): T | null {
  const candidates = interfaces.filter(
    (item) =>
      item.oper_status === 1 &&
      !/loopback/i.test(`${item.name} ${item.description ?? ""}`),
  );
  if (candidates.length === 0) return interfaces[0] ?? null;

  const traffic = (item: T) => trafficById.get(item.id) ?? 0;
  const busiest = candidates
    .filter((item) => traffic(item) > 0)
    .reduce<T | null>(
      (best, item) =>
        best == null || traffic(item) > traffic(best) ? item : best,
      null,
    );
  if (busiest) return busiest;

  const wifi = candidates.find(
    (item) =>
      item.name.startsWith("wireless_") ||
      /^wi[\s-]?fi\b/i.test(item.description?.trim() ?? ""),
  );
  return wifi ?? candidates[0];
}

/** Rates are shown in Mbps so device views match the Grafana panels. */
export function formatMbps(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value)
    ? "—"
    : `${(value / 1_000_000).toFixed(2)} Mbps`;
}

export function formatPercent(
  value: number | null | undefined,
  digits = 1,
): string {
  return value == null || !Number.isFinite(value)
    ? "—"
    : `${value.toFixed(digits)}%`;
}

/** Highest port utilization on a device, for the switch summary tiles. */
export function peakUtilization(
  rows: readonly Pick<
    InterfaceSummary,
    "in_utilization_percent" | "out_utilization_percent"
  >[],
): number | null {
  let peak: number | null = null;
  for (const row of rows) {
    for (const value of [
      row.in_utilization_percent,
      row.out_utilization_percent,
    ]) {
      if (value == null || !Number.isFinite(value)) continue;
      if (peak == null || value > peak) peak = value;
    }
  }
  return peak;
}

/** Keep only the fields an edit actually changed so untouched values stay unpinned. */
export function changedDeviceFields(
  body: Partial<DeviceV1Create>,
  current: Partial<Record<keyof DeviceV1Create, unknown>>,
): DeviceV1Update {
  const changed: Record<string, unknown> = {};
  for (const field of Object.keys(body) as (keyof DeviceV1Create)[]) {
    if (body[field] !== current[field]) {
      changed[field] = body[field];
    }
  }
  return changed as DeviceV1Update;
}

/** Fetch a single device metric time series from the generic endpoint. */
export async function fetchDeviceMetric(
  deviceId: string,
  metricKey: string,
  rangeHours: number,
): Promise<DeviceMetricResponse> {
  const baseUrl = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "";
  const token = getAccessToken();
  const headers: HeadersInit = {
    "Content-Type": "application/json",
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const response = await fetch(
    `${baseUrl}/api/v1/devices/${deviceId}/metrics/${metricKey}?range_hours=${rangeHours}`,
    { headers }
  );

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Request failed" }));
    throw new Error(errorMessage(error));
  }

  return response.json();
}
