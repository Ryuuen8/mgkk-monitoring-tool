import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";
import DeviceDetailV1 from "./DeviceDetailV1";
import {
  api,
  fetchDeviceMetric,
  type DeviceBandwidth,
  type DeviceHostMetrics,
  type DeviceV1,
  type InterfaceConnectivity,
  type NetworkInterface,
} from "../api/client";
import { useLiveEvents, type LiveEvent } from "../hooks/useLiveEvents";

const setOption = vi.fn();

vi.mock("echarts/core", () => ({
  use: vi.fn(),
  init: vi.fn(() => ({
    setOption,
    resize: vi.fn(),
    dispose: vi.fn(),
  })),
}));

vi.mock("../hooks/useLiveEvents", () => ({
  useLiveEvents: vi.fn(),
}));

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return {
    ...actual,
    api: { ...actual.api, GET: vi.fn(), PATCH: vi.fn() },
    fetchDeviceMetric: vi.fn(),
  };
});

const getMock = api.GET as unknown as ReturnType<typeof vi.fn>;
const fetchMetricMock = vi.mocked(fetchDeviceMetric);
let liveEventHandler: ((event: LiveEvent) => void) | undefined;
let activeQueryClient: QueryClient;

const device: DeviceV1 = {
  id: "dev-1",
  site_id: "site-1",
  name: "PC12",
  ip_address: "192.0.2.10",
  mac_address: null,
  collector: "generic_snmp",
  device_type: "other",
  check_type: "ping_only",
  credential_profile_id: null,
  ssh_credential_profile_id: null,
  vendor: null,
  model: null,
  os_family: null,
  os_version: null,
  serial_number: null,
  profile: null,
  profile_pinned: false,
  basic_metrics_only: false,
  ping_count: 5,
  ping_timeout_seconds: 2,
  parent_device_id: null,
  parent_name: null,
  active: true,
  cpu_usage_percent: null,
  memory_total_bytes: null,
  memory_used_bytes: null,
  disk_total_bytes: null,
  disk_used_bytes: null,
  temperature_celsius: null,
  voltage_volts: null,
  fan_speed_rpm: null,
  fans_ok: null,
  power_supplies_ok: null,
  power_supplies_total: null,
  power_supplies_failed: null,
  uptime_seconds: null,
  dhcp_lease_count: null,
  arp_entry_count: null,
  created_at: "2026-11-16T08:00:00Z",
  updated_at: "2026-11-16T08:00:00Z",
};

function bandwidth(points: number): DeviceBandwidth {
  const samples = Array.from({ length: points }, (_, index) => ({
    t: 1_790_000_000 + index * 300,
    value: 1_000_000 + index,
  }));
  return {
    device_id: "dev-1",
    range_seconds: 86_400,
    step_seconds: 300,
    summary: {
      current_in_bits_per_second: null,
      current_out_bits_per_second: null,
      peak_in_bits_per_second: null,
      peak_out_bits_per_second: null,
    },
    in_bits_per_second: samples,
    out_bits_per_second: samples,
    in_utilization_percent: samples,
    out_utilization_percent: samples,
  };
}

type StubOptions = {
  bandwidthBody: DeviceBandwidth;
  interfaces?: unknown[];
  connectivity?: unknown[];
  hostMetrics?: DeviceHostMetrics;
};

const interfaceRow: NetworkInterface = {
  id: 7,
  device_id: 1,
  if_index: 1,
  name: "GigabitEthernet1/0/1",
  description: null,
  admin_status: 1,
  oper_status: 1,
  speed_bps: 1_000_000_000,
  speed_override_bps: null,
  last_polled_at: null,
  created_at: "2026-11-16T08:00:00Z",
  updated_at: "2026-11-16T08:00:00Z",
};

const connectivityRows: InterfaceConnectivity[] = [
  {
    interface_id: 7,
    name: "GigabitEthernet1/0/1",
    description: null,
    admin_status: 1,
    oper_status: 1,
    speed_bps: 1_000_000_000,
    speed_override_bps: null,
    attachments: [
      {
        kind: "neighbor",
        protocol: "lldp",
        remote_name: "core-sw",
        remote_interface: "GigabitEthernet1/0/24",
        remote_platform: null,
        remote_address: null,
        mac: null,
        vlan_id: null,
        last_seen_at: null,
      },
    ],
  },
];

function stubApi({
  bandwidthBody,
  interfaces = [],
  connectivity = [],
  hostMetrics = { available: false },
}: StubOptions) {
  getMock.mockImplementation(async (path: string) => {
    switch (path) {
      case "/api/v1/devices/status":
        return {
          data: [
            {
              device_id: "dev-1",
              name: "PC12",
              up: true,
              latency_ms: 1.2,
              packet_loss_percent: 0,
              last_seen_at: "2026-11-20T02:00:00Z",
            },
          ],
        };
      case "/api/v1/devices/{device_id}":
        return { data: device };
      case "/api/v1/devices/{device_id}/metrics":
        return {
          data: {
            device_id: "dev-1",
            latency: [{ t: 1_790_000_000, value: 1.2 }],
            packet_loss_percent: [],
          },
        };
      case "/api/v1/devices/{device_id}/interfaces":
        return { data: interfaces };
      case "/api/v1/devices/{device_id}/interfaces/summary":
        return { data: [] };
      case "/api/v1/devices/{device_id}/interfaces/{interface_id}/metrics":
        return {
          data: {
            interface_id: 7,
            interface_name: "GigabitEthernet1/0/1",
            range_seconds: 86_400,
            step_seconds: 300,
            summary: {
              current_in_bits_per_second: null,
              current_out_bits_per_second: null,
              peak_in_bits_per_second: null,
              peak_out_bits_per_second: null,
            },
            in_bits_per_second: [],
            out_bits_per_second: [],
            in_errors_per_second: [],
            out_errors_per_second: [],
            crc_errors_per_second: [],
            in_discards_per_second: [],
            out_discards_per_second: [],
            in_utilization_percent: [],
            out_utilization_percent: [],
          },
        };
      case "/api/v1/devices/{device_id}/connectivity":
        return { data: connectivity };
      case "/api/v1/devices/{device_id}/bandwidth":
        return { data: bandwidthBody };
      case "/api/v1/devices/{device_id}/host-metrics":
        return { data: hostMetrics };
      default:
        throw new Error(`unexpected GET ${path}`);
    }
  });
}

function wrapper({ children }: { children: ReactNode }) {
  activeQueryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return (
    <MemoryRouter initialEntries={["/devices/dev-1"]}>
      <QueryClientProvider client={activeQueryClient}>{children}</QueryClientProvider>
    </MemoryRouter>
  );
}

function renderDetail() {
  return render(
    <DeviceDetailV1
      deviceId="dev-1"
      canManage={false}
      onBack={vi.fn()}
      onEdit={vi.fn()}
      onCoverage={vi.fn()}
    />,
    { wrapper },
  );
}

beforeEach(() => {
  setOption.mockClear();
  getMock.mockReset();
  fetchMetricMock.mockReset();
  fetchMetricMock.mockImplementation(async (_deviceId, metricKey, rangeHours) => ({
    metric_key: metricKey,
    unit: "",
    step_seconds: 30,
    range_seconds: rangeHours * 3600,
    current: 1,
    points: [{ t: 1_790_000_000, value: 1 }],
    observed_at: new Date().toISOString(),
    stale: false,
  }));
  liveEventHandler = undefined;
  vi.mocked(useLiveEvents).mockImplementation((handler) => {
    liveEventHandler = handler;
    return "live";
  });
});

afterEach(() => {
  cleanup();
});

describe("DeviceDetailV1 bandwidth chart", () => {
  it("explains missing telemetry instead of drawing an empty chart", async () => {
    stubApi({ bandwidthBody: bandwidth(0) });
    renderDetail();

    expect(
      await screen.findByText(/No interface telemetry in this range/),
    ).toBeTruthy();
    expect(
      screen.queryByRole("img", {
        name: /aggregate bandwidth and utilization/,
      }),
    ).toBeNull();
  });

  it("draws the chart and marks samples when the window is sparse", async () => {
    stubApi({ bandwidthBody: bandwidth(2) });
    renderDetail();

    expect(
      await screen.findByRole("img", {
        name: "PC12 aggregate bandwidth and utilization",
      }),
    ).toBeTruthy();
    await waitFor(() => {
      const calls = setOption.mock.calls.map(([options]) => options);
      expect(
        calls.some(
          (options) =>
            Array.isArray(options?.series) &&
            options.series[0]?.name === "Inbound",
        ),
      ).toBe(true);
    });

    const bandwidthOptions = setOption.mock.calls
      .map(([options]) => options)
      .find(
        (options) =>
          options?.series?.length === 4 && options.series[0]?.name === "Inbound",
      );
    expect(bandwidthOptions?.series).toHaveLength(4);
    for (const series of bandwidthOptions.series) {
      expect(series.showSymbol).toBe(true);
    }
  });

  it("shows what each interface is connected to", async () => {
    stubApi({
      bandwidthBody: bandwidth(0),
      interfaces: [interfaceRow],
      connectivity: connectivityRows,
    });
    renderDetail();

    fireEvent.click(
      await screen.findByRole("button", {
        name: "Show all interfaces (1)",
      }),
    );

    expect(
      await screen.findByText("core-sw · GigabitEthernet1/0/24"),
    ).toBeTruthy();
  });
});

describe("DeviceDetailV1 live graphs", () => {
  it("refreshes only the open device after its next metrics scrape", async () => {
    vi.useFakeTimers({
      shouldAdvanceTime: true,
      toFake: ["setTimeout", "clearTimeout"],
    });
    try {
      stubApi({ bandwidthBody: bandwidth(2), interfaces: [interfaceRow] });
      const view = renderDetail();
      await screen.findByRole("img", {
        name: "PC12 aggregate bandwidth and utilization",
      });
      await waitFor(() => expect(fetchMetricMock).toHaveBeenCalledTimes(7));
      expect(screen.getByText("Live updates")).toBeTruthy();

      const graphPaths = [
        "/api/v1/devices/{device_id}",
        "/api/v1/devices/{device_id}/metrics",
        "/api/v1/devices/{device_id}/interfaces",
        "/api/v1/devices/{device_id}/interfaces/summary",
        "/api/v1/devices/{device_id}/interfaces/{interface_id}/metrics",
        "/api/v1/devices/{device_id}/bandwidth",
      ];
      const callCount = (path: string) =>
        getMock.mock.calls.filter(([requestedPath]) => requestedPath === path).length;
      await waitFor(() => {
        for (const path of graphPaths) expect(callCount(path)).toBeGreaterThan(0);
      });
      const initialCounts = Object.fromEntries(
        graphPaths.map((path) => [path, callCount(path)]),
      );
      const initialMetricCalls = fetchMetricMock.mock.calls.length;

      act(() => {
        liveEventHandler?.({ type: "device_metrics", device_id: "dev-other" });
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(16_000);
      });
      for (const path of graphPaths) {
        expect(callCount(path)).toBe(initialCounts[path]);
      }

      act(() => {
        liveEventHandler?.({ type: "device_metrics", device_id: "dev-1" });
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(15_999);
      });
      for (const path of graphPaths) {
        expect(callCount(path)).toBe(initialCounts[path]);
      }
      expect(fetchMetricMock).toHaveBeenCalledTimes(initialMetricCalls);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      await waitFor(() => {
        for (const path of graphPaths) {
          expect(callCount(path)).toBeGreaterThan(initialCounts[path]);
        }
        expect(fetchMetricMock.mock.calls.length).toBeGreaterThan(initialMetricCalls);
      });

      act(() => {
        liveEventHandler?.({ type: "device_metrics", device_id: "dev-1" });
      });
      view.unmount();
      const callsAfterUnmount = getMock.mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(16_000);
      });
      expect(getMock).toHaveBeenCalledTimes(callsAfterUnmount);
    } finally {
      vi.useRealTimers();
    }
  });

  it("uses the current metric value instead of the downsampled ring value", async () => {
    stubApi({ bandwidthBody: bandwidth(0) });
    fetchMetricMock.mockImplementation(async (_deviceId, metricKey, rangeHours) => ({
      metric_key: metricKey,
      unit: "%",
      step_seconds: 300,
      range_seconds: rangeHours * 3600,
      current: 42,
      points: [{ t: 1_790_000_000, value: 4 }],
      observed_at: new Date().toISOString(),
      stale: false,
    }));
    renderDetail();

    await waitFor(() => {
      const calls = setOption.mock.calls.map(([options]) => options);
      expect(calls.some((options) =>
        options?.series?.length === 1 &&
        options.series[0]?.type === "pie" &&
        options.series[0]?.data?.[0]?.value === 42,
      )).toBe(true);
    });
  });

  it("shows LibreHardwareMonitor readings for the host", async () => {
    stubApi({
      bandwidthBody: bandwidth(0),
      hostMetrics: {
        available: true,
        hostname: "MGKKPC-01",
        cpu_temperature_celsius: 57.5,
        cpu_hardware: "AMD Ryzen 5 5600G",
        cpu_sensor: "Core (Tctl/Tdie)",
        reader_ok: true,
        last_read_at: "2026-12-13T01:00:00Z",
        range_seconds: 86_400,
        step_seconds: 300,
        cpu_history: [
          { t: 1_765_000_000, value: 55.5 },
          { t: 1_765_000_300, value: 57.5 },
        ],
        sensors: [
          {
            hardware: "AMD Ryzen 5 5600G",
            sensor: "Core (Tctl/Tdie)",
            value_celsius: 57.5,
          },
          {
            hardware: "Nuvoton NCT6687D",
            sensor: "System",
            value_celsius: 42,
          },
        ],
      },
    });
    renderDetail();

    expect(await screen.findByText("Host sensors")).toBeTruthy();
    expect(await screen.findByText("Host CPU temperature")).toBeTruthy();
    await waitFor(() => {
      const calls = setOption.mock.calls.map(([options]) => options);
      expect(
        calls.some(
          (options) =>
            options?.yAxis?.name === "°C" &&
            options.series?.[0]?.data?.length === 2,
        ),
      ).toBe(true);
    });
    expect(screen.getAllByText("57.5 °C").length).toBeGreaterThan(0);
    expect(screen.getByText("Healthy")).toBeTruthy();
    expect(
      screen.getAllByText("Core (Tctl/Tdie)", { exact: false }).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByText("Temperature")).toBeNull();
    expect(screen.getByText("Fan health")).toBeTruthy();
  });

  it("applies health events without waiting for historical queries", async () => {
    stubApi({ bandwidthBody: bandwidth(0) });
    renderDetail();
    await screen.findByText("Device facts");
    await waitFor(() => {
      expect(activeQueryClient.getQueryData(["v1-device", "dev-1"])).toBeDefined();
    });

    act(() => {
      liveEventHandler?.({
        type: "device_health",
        device_id: "dev-1",
        cpu_usage_percent: 47.5,
        memory_used_bytes: 600,
        memory_total_bytes: 1_000,
        temperature_celsius: 42,
        fans_ok: false,
      });
    });

    expect(activeQueryClient.getQueryData<DeviceV1>(["v1-device", "dev-1"]))
      .toMatchObject({
        name: "PC12",
        cpu_usage_percent: 47.5,
        memory_used_bytes: 600,
        memory_total_bytes: 1_000,
        temperature_celsius: 42,
        fans_ok: false,
      });
  });
});
