import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import DiscoveryQueue from "./DiscoveryQueue";
import { api } from "../api/client";

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      GET: vi.fn(),
      POST: vi.fn(),
      PATCH: vi.fn(),
      DELETE: vi.fn(),
    },
  };
});

const getMock = api.GET as unknown as Mock;
const postMock = api.POST as unknown as Mock;
const patchMock = api.PATCH as unknown as Mock;
const deleteMock = api.DELETE as unknown as Mock;

const site = {
  id: 1,
  code: "LAB",
  name: "Lab",
  address: null,
  timezone: "UTC",
  notes: null,
  created_at: "2026-11-16T08:00:00Z",
  updated_at: "2026-11-16T08:00:00Z",
};

const subnet = {
  id: 4,
  site,
  cidr: "192.168.50.0/29",
  enabled: true,
  scan_interval_seconds: 3600,
  ping_rate_pps: 50,
  snmp_rate_pps: 10,
  ping_timeout_ms: 1000,
  snmp_timeout_seconds: 2,
  created_by: "admin",
  credentials: [
    {
      credential_profile_id: 2,
      priority: 0,
      credential_profile: {
        id: 2,
        name: "Lab SNMP",
        credential_type: "snmp_v2c",
      },
    },
  ],
  created_at: "2026-11-16T08:00:00Z",
  updated_at: "2026-11-16T08:00:00Z",
};

const run = {
  id: 9,
  subnet_id: 4,
  site_id: 1,
  cidr: "192.168.50.0/29",
  status: "completed",
  requested_by: "admin",
  total_hosts: 6,
  responsive_hosts: 2,
  snmp_hosts: 1,
  candidate_count: 1,
  error: null,
  started_at: "2026-11-16T09:00:00Z",
  finished_at: "2026-11-16T09:00:20Z",
  created_at: "2026-11-16T09:00:00Z",
};

const candidate = {
  id: 11,
  site_id: 1,
  site,
  ip_address: "192.168.50.10",
  mac: "aa:bb:cc:dd:ee:10",
  sys_name: "lab-sw1",
  sys_descr: "Cisco IOS XE Software",
  sys_object_id: "1.3.6.1.4.1.9.1.2494",
  vendor: "Cisco",
  model: "C9300-48P",
  serial_number: "FCW1234",
  os_family: "iosxe",
  os_version: "17.9.4",
  device_type: "switch",
  detected_profile: "cisco-iosxe",
  profile_matched: true,
  credential_profile_id: 2,
  credential_profile: {
    id: 2,
    name: "Lab SNMP",
    credential_type: "snmp_v2c",
  },
  state: "pending",
  device_id: null,
  first_seen_at: "2026-11-16T09:00:05Z",
  last_seen_at: "2026-11-16T09:00:05Z",
  reviewed_by: null,
  reviewed_at: null,
  note: null,
  created_at: "2026-11-16T09:00:05Z",
};

const summary = {
  subnets: 1,
  pending: 1,
  needs_profile: 0,
  approved: 0,
  ignored: 0,
  duplicate: 0,
  active_runs: 0,
  latest_run: run,
};

const credentials = [
  {
    id: 2,
    name: "Lab SNMP",
    credential_type: "snmp_v2c",
    username: null,
    auth_protocol: null,
    privacy_protocol: null,
    port: 161,
    verify_tls: true,
    secret_configured: true,
    privacy_secret_configured: false,
    created_at: "2026-11-16T08:00:00Z",
    updated_at: "2026-11-16T08:00:00Z",
  },
];

function page<T>(items: T[]) {
  return { items, total: items.length, limit: 100, offset: 0 };
}

beforeEach(() => {
  getMock.mockImplementation((path: string) => {
    switch (path) {
      case "/api/discovery/summary":
        return Promise.resolve({ data: summary });
      case "/api/discovery/subnets":
        return Promise.resolve({ data: page([subnet]) });
      case "/api/discovery/runs":
        return Promise.resolve({ data: page([run]) });
      case "/api/discovery/candidates":
        return Promise.resolve({ data: page([candidate]) });
      case "/api/credential-profiles":
        return Promise.resolve({ data: credentials });
      case "/api/sites":
        return Promise.resolve({ data: page([site]) });
      default:
        return Promise.resolve({ error: { detail: `unexpected ${path}` } });
    }
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderQueue(canManage = false) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  render(
    <DiscoveryQueue
      canOperate
      canManage={canManage}
      onOpenDevice={vi.fn()}
    />,
    { wrapper },
  );
}

describe("DiscoveryQueue", () => {
  it("shows subnets, candidates and recent scans", async () => {
    renderQueue();

    expect((await screen.findAllByText("192.168.50.0/29")).length).toBeGreaterThan(0);
    expect(await screen.findByText("lab-sw1")).toBeTruthy();
    expect(screen.getByText("Cisco C9300-48P")).toBeTruthy();
    expect(screen.getByText("cisco-iosxe")).toBeTruthy();
    expect(screen.getByLabelText("Discovery summary").textContent).toContain(
      "1 pending",
    );
    expect(screen.getByText("2/6")).toBeTruthy();
  });

  it("queues a scan for a subnet", async () => {
    postMock.mockResolvedValue({ data: { ...run, status: "queued" } });
    renderQueue();

    fireEvent.click(await screen.findByRole("button", { name: "Scan now" }));

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        "/api/discovery/subnets/{subnet_id}/scan",
        { params: { path: { subnet_id: 4 } } },
      ),
    );
    expect(
      await screen.findByText(/Scan queued/i),
    ).toBeTruthy();
  });

  it("approves a pending candidate", async () => {
    postMock.mockResolvedValue({
      data: { ...candidate, state: "approved", device_id: 21 },
    });
    renderQueue();

    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        "/api/discovery/candidates/{candidate_id}/approve",
        {
          params: { path: { candidate_id: 11 } },
          body: {},
        },
      ),
    );
    expect(
      await screen.findByText(/Device approved/i),
    ).toBeTruthy();
  });

  it("only shows management controls to admins", async () => {
    renderQueue(false);
    expect(await screen.findByText("lab-sw1")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Add scan target/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Disable" })).toBeNull();
    expect(patchMock).not.toHaveBeenCalled();
    expect(deleteMock).not.toHaveBeenCalled();
  });
});
