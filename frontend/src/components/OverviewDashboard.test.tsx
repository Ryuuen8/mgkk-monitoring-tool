import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import OverviewDashboard from "./OverviewDashboard";
import {
  api,
  fetchDeviceMetric,
  type AlertEvent,
  type DeviceV1,
  type DeviceV1Status,
} from "../api/client";

vi.mock("echarts/core", () => ({
  init: vi.fn(() => ({
    setOption: vi.fn(),
    resize: vi.fn(),
    dispose: vi.fn(),
  })),
  use: vi.fn(),
}));
vi.mock("echarts/charts", () => ({
  LineChart: {},
  BarChart: {},
  PieChart: {},
}));
vi.mock("echarts/components", () => ({
  GridComponent: {},
  LegendComponent: {},
  TooltipComponent: {},
  TitleComponent: {},
}));
vi.mock("echarts/renderers", () => ({ CanvasRenderer: {} }));

vi.mock("../hooks/useLiveEvents", () => ({
  useLiveEvents: () => "live",
}));

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return {
    ...actual,
    api: { ...actual.api, GET: vi.fn() },
    fetchDeviceMetric: vi.fn(),
  };
});

const getMock = api.GET as unknown as ReturnType<typeof vi.fn>;
const metricMock = fetchDeviceMetric as unknown as ReturnType<typeof vi.fn>;

const devices = [
  {
    id: "core-id",
    site_id: "site-id",
    name: "core-sw",
    ip_address: "192.0.2.10",
    collector: "cisco",
    check_type: "snmp",
    active: true,
  },
  {
    id: "edge-id",
    site_id: "site-id",
    name: "edge-rtr",
    ip_address: "192.0.2.20",
    collector: "mikrotik",
    check_type: "snmp",
    active: true,
  },
] as unknown as DeviceV1[];

const statuses: DeviceV1Status[] = [
  {
    device_id: "core-id",
    name: "core-sw",
    up: true,
    latency_ms: 4,
    packet_loss_percent: 0,
    last_seen_at: "2026-12-12T09:00:00Z",
  },
  {
    device_id: "edge-id",
    name: "edge-rtr",
    up: false,
    latency_ms: null,
    packet_loss_percent: null,
    last_seen_at: "2026-12-12T09:00:00Z",
  },
];

const alerts = [
  {
    id: "alert-1",
    fingerprint: "fp-1",
    alertname: "DeviceDown",
    device_name: "edge-rtr",
    site: "LAB",
    severity: "critical",
    status: "firing",
    starts_at: "2026-12-12T09:00:00Z",
    ends_at: null,
    summary: "edge-rtr is down",
    description: null,
    labels: { device_id: "edge-id" },
    annotations: {},
    acknowledged_at: null,
    acknowledged_by: null,
    suppressed: false,
    last_received_at: "2026-12-12T09:00:00Z",
    created_at: "2026-12-12T09:00:00Z",
    updated_at: "2026-12-12T09:00:00Z",
  },
] as unknown as AlertEvent[];

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  getMock.mockReset();
  metricMock.mockReset();
  getMock.mockImplementation(async (path: string) => {
    if (path === "/api/v1/devices") {
      return { data: { items: devices, total: devices.length } };
    }
    if (path === "/api/v1/devices/status") return { data: statuses };
    if (path === "/api/v1/alerts") {
      return { data: { items: alerts, total: alerts.length } };
    }
    throw new Error(`Unexpected path ${path}`);
  });
  metricMock.mockImplementation(async (_deviceId: string, metricKey: string) => ({
    metric_key: metricKey,
    unit: metricKey === "latency" ? "ms" : "%",
    step_seconds: 300,
    range_seconds: 86_400,
    current: 12,
    points: [{ t: 1_700_000_000, value: 12 }],
  }));
});

afterEach(cleanup);

describe("OverviewDashboard", () => {
  it("shows fleet health, alerts, and telemetry for an up device", async () => {
    render(
      <OverviewDashboard
        apiStatus="online"
        onOpenDevice={vi.fn()}
        onDevices={vi.fn()}
        onAlerts={vi.fn()}
      />,
      { wrapper },
    );

    expect(await screen.findByText("Fleet status")).toBeTruthy();
    expect(screen.getByText("Device graphs")).toBeTruthy();
    expect(screen.getByText("Needs attention")).toBeTruthy();
    expect(await screen.findByText("DeviceDown")).toBeTruthy();
    expect(screen.getAllByText("edge-rtr").length).toBeGreaterThan(0);

    await waitFor(() =>
      expect(metricMock).toHaveBeenCalledWith("core-id", "latency", 24),
    );
  });

  it("switches the device graph source when another device is selected", async () => {
    render(
      <OverviewDashboard
        apiStatus="online"
        onOpenDevice={vi.fn()}
        onDevices={vi.fn()}
        onAlerts={vi.fn()}
      />,
      { wrapper },
    );

    await screen.findByText("DeviceDown");
    const select = screen.getByLabelText("Device") as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "edge-id" } });

    await waitFor(() =>
      expect(metricMock).toHaveBeenCalledWith("edge-id", "latency", 24),
    );
  });
});
