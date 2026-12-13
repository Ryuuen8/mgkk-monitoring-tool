import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import TopologyMap from "./TopologyMap";
import { detectIconType } from "./topologyIcons";
import { api, type Topology } from "../api/client";

const add = vi.fn();
const on = vi.fn();
const graph = {
  elements: () => ({ remove: vi.fn() }),
  add,
  layout: vi.fn(() => ({ run: vi.fn() })),
  off: vi.fn(),
  on,
  destroy: vi.fn(),
};

vi.mock("cytoscape", () => ({
  default: vi.fn(() => graph),
}));

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return {
    ...actual,
    api: { ...actual.api, GET: vi.fn() },
  };
});

const getMock = api.GET as unknown as ReturnType<typeof vi.fn>;

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const topology: Topology = {
  nodes: [
    {
      device_id: "core-id",
      name: "core-sw",
      site: "LAB",
      device_type: "switch",
      up: true,
      last_seen_at: "2026-11-16T08:00:00Z",
    },
    {
      device_id: "edge-id",
      name: "edge-sw",
      site: "LAB",
      device_type: "switch",
      up: false,
      last_seen_at: null,
    },
  ],
  links: [
    {
      id: 1,
      source_device_id: "core-id",
      source_interface: "Gi1/0/1",
      target_device_id: "edge-id",
      target_interface: "Gi1/0/24",
      target_name: "edge-sw",
      target_address: "192.0.2.2",
      target_platform: "C9300",
      protocol: "lldp",
      status: "active",
      utilization_percent: 82,
      last_seen_at: "2026-11-16T08:00:00Z",
    },
    {
      id: 2,
      source_device_id: "edge-id",
      source_interface: "Gi1/0/2",
      target_device_id: null,
      target_interface: null,
      target_name: "pc12",
      target_address: "192.0.2.50",
      target_platform: null,
      protocol: "cdp",
      status: "stale",
      utilization_percent: null,
      last_seen_at: "2026-11-16T08:00:00Z",
    },
  ],
  metrics_available: true,
  generated_at: "2026-11-16T08:00:00Z",
};

beforeEach(() => {
  add.mockClear();
  on.mockClear();
  getMock.mockReset();
});

afterEach(() => {
  cleanup();
});

describe("TopologyMap", () => {
  it("auto-detects the icon from the device name before the saved role", () => {
    expect(detectIconType("PC12", null, "access_point")).toBe("other");
    expect(detectIconType("Bryan", null, "other")).toBe("other");
    expect(detectIconType("NOAH'S ARK", null, "router")).toBe("router");
    expect(detectIconType("core-sw", null, "other")).toBe("switch");
    expect(detectIconType("edge-rtr", null, "other")).toBe("router");
    expect(detectIconType("fw01", null, "other")).toBe("firewall");
    expect(detectIconType("srv01", null, "other")).toBe("server");
    expect(detectIconType("ap-3", null, "other")).toBe("access_point");
    expect(detectIconType("mystery", null, "other")).toBe("other");
    expect(detectIconType("mystery", null, "nonsense")).toBe("other");
    expect(detectIconType("mystery", "srv01", "other")).toBe("server");
  });

  it("colours nodes by status and links by utilization", async () => {
    const onOpenDevice = vi.fn();
    getMock.mockResolvedValue({ data: topology });
    render(<TopologyMap onOpenDevice={onOpenDevice} />, { wrapper });

    await waitFor(() => expect(add).toHaveBeenCalled());
    const elements = add.mock.calls[0][0] as {
      data: Record<string, unknown>;
      classes?: string;
    }[];
    const byId = new Map(elements.map((item) => [item.data.id, item]));

    expect(byId.get("core-id")?.data.status).toBe("up");
    expect(byId.get("edge-id")?.data.status).toBe("down");
    expect(byId.get("ghost-2")?.data.status).toBe("ghost");
    expect(byId.get("ghost-2")?.data.label).toBe("pc12");

    expect(byId.get("link-1")?.data.color).toBe("#e2726e");
    expect(byId.get("link-1")?.data.label).toBe("82%");
    expect(byId.get("link-2")?.classes).toBe("stale");

    const tap = on.mock.calls.find(([event]) => event === "tap")?.[2] as (
      event: unknown,
    ) => void;
    tap({ target: { data: () => ({ id: "core-id", ghost: false }) } });
    expect(onOpenDevice).toHaveBeenCalledWith("core-id");
    tap({ target: { data: () => ({ id: "ghost-2", ghost: true }) } });
    expect(onOpenDevice).toHaveBeenCalledTimes(1);
  });

  it("explains when Prometheus metrics are unavailable", async () => {
    getMock.mockResolvedValue({
      data: { ...topology, metrics_available: false },
    });
    render(<TopologyMap onOpenDevice={vi.fn()} />, { wrapper });

    expect(
      await screen.findByText(/Prometheus is unreachable/i),
    ).toBeTruthy();
    expect(screen.getByText(/2 devices/)).toBeTruthy();
  });
});
