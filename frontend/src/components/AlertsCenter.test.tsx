import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import AlertsCenter from "./AlertsCenter";
import { api } from "../api/client";

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return {
    ...actual,
    api: { ...actual.api, GET: vi.fn(), POST: vi.fn(), DELETE: vi.fn() },
  };
});

vi.mock("../hooks/useLiveEvents", () => ({ useLiveEvents: vi.fn() }));

const getMock = api.GET as unknown as Mock;
const postMock = api.POST as unknown as Mock;
const deleteMock = api.DELETE as unknown as Mock;

const alert = {
  id: "alert-1",
  fingerprint: "fp-1",
  alertname: "DeviceDown",
  device_name: "core-rtr1",
  site: "HQ",
  severity: "critical",
  status: "firing",
  starts_at: "2026-11-16T10:00:00Z",
  ends_at: null,
  summary: "core-rtr1 is unreachable",
  description: null,
  labels: { alertname: "DeviceDown", device: "core-rtr1", site: "HQ" },
  annotations: {},
  acknowledged_at: null,
  acknowledged_by: null,
  suppressed: false,
  last_received_at: "2026-11-16T10:01:00Z",
  created_at: "2026-11-16T10:00:00Z",
  updated_at: "2026-11-16T10:01:00Z",
};

const silence = {
  id: "silence-1",
  status: { state: "active" },
  matchers: [
    { name: "alertname", value: "DeviceDown", isRegex: false },
    { name: "device", value: "core-rtr1", isRegex: false },
  ],
  startsAt: "2026-11-16T10:00:00Z",
  endsAt: "2026-11-16T14:00:00Z",
  createdBy: "operator",
  comment: "DeviceDown on core-rtr1",
};

function renderCenter(canOperate = true) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  render(<AlertsCenter canOperate={canOperate} onOpenDevice={vi.fn()} />, {
    wrapper,
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

describe("AlertsCenter silences", () => {
  it("creates a silence from an active alert", async () => {
    getMock.mockImplementation((path: string) =>
      path === "/api/v1/alerts"
        ? { data: { items: [alert], total: 1, limit: 100, offset: 0 } }
        : { data: [] },
    );
    postMock.mockResolvedValue({ data: { silenceID: "silence-1" } });

    renderCenter();

    const silenceButton = await screen.findByRole("button", { name: "Silence" });
    silenceButton.click();

    expect(await screen.findByText("Silence DeviceDown")).toBeTruthy();
    screen.getByRole("button", { name: "Create silence" }).click();

    expect(postMock).toHaveBeenCalledWith("/api/v1/silences", {
      body: {
        matchers: [
          { name: "alertname", value: "DeviceDown", isRegex: false },
          { name: "device", value: "core-rtr1", isRegex: false },
          { name: "site", value: "HQ", isRegex: false },
        ],
        starts_at: expect.any(String),
        ends_at: expect.any(String),
        created_by: "operator",
        comment: "DeviceDown on core-rtr1",
      },
    });
    expect(await screen.findByText("Silence created.")).toBeTruthy();
  });

  it("lists silences and ends one", async () => {
    getMock.mockImplementation((path: string) =>
      path === "/api/v1/alerts"
        ? { data: { items: [alert], total: 1, limit: 100, offset: 0 } }
        : { data: [silence] },
    );
    deleteMock.mockResolvedValue({ data: undefined });
    vi.spyOn(window, "confirm").mockReturnValue(true);

    renderCenter();

    (await screen.findByRole("tab", { name: "Silences" })).click();
    expect(
      await screen.findByText("alertname=DeviceDown, device=core-rtr1"),
    ).toBeTruthy();

    screen.getByRole("button", { name: "End" }).click();

    expect(deleteMock).toHaveBeenCalledWith("/api/v1/silences/{silence_id}", {
      params: { path: { silence_id: "silence-1" } },
    });
  });

  it("hides alert and silence actions from viewers", async () => {
    getMock.mockImplementation((path: string) => {
      if (path === "/api/v1/alerts") {
        return { data: { items: [alert], total: 1, limit: 100, offset: 0 } };
      }
      if (path === "/api/v1/silences") return { data: [silence] };
      return { data: { items: [] } };
    });

    renderCenter(false);

    expect(await screen.findByText("DeviceDown")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Silence" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Acknowledge" })).toBeNull();

    (await screen.findByRole("tab", { name: "Silences" })).click();
    expect(
      await screen.findByText("alertname=DeviceDown, device=core-rtr1"),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "End" })).toBeNull();

    (await screen.findByRole("tab", { name: "Maintenance" })).click();
    expect(
      await screen.findByText("No planned-work windows are scheduled."),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Create window" })).toBeNull();
  });
});
