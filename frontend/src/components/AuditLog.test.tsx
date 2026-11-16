import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import AuditLog from "./AuditLog";
import { api } from "../api/client";

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return { ...actual, api: { ...actual.api, GET: vi.fn() } };
});

const getMock = api.GET as unknown as Mock;

const page = {
  items: [
    {
      id: 2,
      created_at: "2026-11-16T10:00:00Z",
      actor_username: "admin",
      actor_role: "admin",
      action: "device.create",
      target_type: "device",
      target_id: "11111111-1111-1111-1111-111111111111",
      summary: "Created device core-rtr1",
      details: { name: "core-rtr1", ip_address: "192.0.2.10" },
    },
    {
      id: 1,
      created_at: "2026-11-16T09:00:00Z",
      actor_username: "operator",
      actor_role: "operator",
      action: "alert.acknowledge",
      target_type: "alert",
      target_id: null,
      summary: "Acknowledged alert DeviceDown",
      details: {},
    },
  ],
  total: 2,
  limit: 50,
  offset: 0,
};

function renderAuditLog() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  render(<AuditLog />, { wrapper });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("AuditLog", () => {
  it("lists entries with actor, action and details", async () => {
    getMock.mockResolvedValue({ data: page });

    renderAuditLog();

    expect(await screen.findByText("Created device core-rtr1")).toBeTruthy();
    expect(screen.getAllByText("admin").length).toBeGreaterThan(0);
    expect(screen.getByText("device.create")).toBeTruthy();
    expect(
      screen.getByText('{"name":"core-rtr1","ip_address":"192.0.2.10"}'),
    ).toBeTruthy();
    expect(screen.getByText("Acknowledged alert DeviceDown")).toBeTruthy();
    expect(screen.getByText("1–2 of 2")).toBeTruthy();
  });

  it("sends actor and action filters", async () => {
    getMock.mockResolvedValue({ data: { ...page, items: [], total: 0 } });

    renderAuditLog();
    await screen.findByText("No audit entries match the current filters.");

    fireEvent.change(screen.getByLabelText("Actor"), {
      target: { value: "operator" },
    });
    fireEvent.change(screen.getByLabelText("Action"), {
      target: { value: "alert.acknowledge" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));

    const lastCall = getMock.mock.calls.at(-1);
    expect(lastCall?.[1].params.query).toMatchObject({
      actor: "operator",
      action: "alert.acknowledge",
      limit: 50,
      offset: 0,
    });
  });
});
