import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import ProfileCoverage from "./ProfileCoverage";
import { api } from "../api/client";

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return { ...actual, api: { ...actual.api, GET: vi.fn() } };
});

const getMock = api.GET as unknown as Mock;

const coverage = {
  profiles: [
    {
      name: "cisco-iosxe",
      known: true,
      device_count: 1,
      devices: [
        {
          device_id: "device-1",
          name: "Lab R1",
          site_code: "LAB",
          profile: "cisco-iosxe",
          profile_pinned: false,
          basic_metrics_only: false,
        },
      ],
    },
    {
      name: "mikrotik-routeros",
      known: true,
      device_count: 0,
      devices: [],
    },
  ],
  unassigned: [
    {
      device_id: "device-3",
      name: "Unknown vendor",
      site_code: "LAB",
      profile: null,
      profile_pinned: false,
      basic_metrics_only: false,
    },
  ],
  basic_metrics_only: [
    {
      device_id: "device-2",
      name: "Vendor X",
      site_code: "LAB",
      profile: null,
      profile_pinned: false,
      basic_metrics_only: true,
    },
  ],
};

function renderCoverage(onOpenDevice = vi.fn()) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  render(<ProfileCoverage onOpenDevice={onOpenDevice} />, { wrapper });
  return onOpenDevice;
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("ProfileCoverage", () => {
  it("shows profiles, flagged devices and unassigned devices", async () => {
    getMock.mockResolvedValue({ data: coverage });

    renderCoverage();

    expect(await screen.findByText("Lab R1 (LAB)")).toBeTruthy();
    expect(screen.getByText("cisco-iosxe")).toBeTruthy();
    expect(screen.getByText("Auto-detect failed — basic metrics only")).toBeTruthy();
    expect(screen.getByText("Unknown vendor")).toBeTruthy();
    expect(screen.getByText(/1 device matched a monitoring profile/)).toBeTruthy();
  });

  it("opens the selected device", async () => {
    getMock.mockResolvedValue({ data: coverage });

    const onOpenDevice = renderCoverage();
    const button = await screen.findByText("Lab R1 (LAB)");
    button.click();

    expect(onOpenDevice).toHaveBeenCalledWith("device-1");
  });

  it("shows an error when coverage cannot be loaded", async () => {
    getMock.mockResolvedValue({ error: { detail: "Prometheus is down" } });

    renderCoverage();

    expect(
      await screen.findByText(/Profile coverage unavailable: Prometheus is down/),
    ).toBeTruthy();
  });
});
