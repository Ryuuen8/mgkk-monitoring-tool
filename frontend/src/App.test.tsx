import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import type { User } from "oidc-client-ts";
import App from "./App";
import { AuthContext, type AuthContextValue } from "./auth/context";
import type { AppRole } from "./auth/token";

vi.mock("./components/DeviceInventoryV1", () => ({
  default: ({ canManage }: { canManage: boolean }) => (
    <div data-testid="inventory" data-can-manage={String(canManage)} />
  ),
}));

vi.mock("./components/AlertsCenter", () => ({
  default: ({ canOperate }: { canOperate: boolean }) => (
    <div data-testid="alerts" data-can-operate={String(canOperate)} />
  ),
}));

vi.mock("./components/CredentialProfiles", () => ({
  default: () => <div data-testid="credentials" />,
}));

vi.mock("./components/AuditLog", () => ({
  default: () => <div data-testid="audit-log" />,
}));

vi.mock("./components/ProfilesAdmin", () => ({
  default: () => <div data-testid="profiles-admin" />,
}));

vi.mock("./components/ProfileCoverage", () => ({
  default: () => <div data-testid="coverage" />,
}));

vi.mock("./components/UiGuide", () => ({
  default: ({
    canManage,
    canManageCredentials,
  }: {
    canManage: boolean;
    canManageCredentials: boolean;
  }) => (
    <div
      data-testid="guide"
      data-can-manage={String(canManage)}
      data-can-manage-credentials={String(canManageCredentials)}
    />
  ),
}));

function renderApp(role: AppRole) {
  const value: AuthContextValue = {
    status: "authenticated",
    user: {
      profile: { preferred_username: `${role}-user` },
    } as unknown as User,
    role,
    error: null,
    login: vi.fn(),
    logout: vi.fn(),
  };
  return render(
    <AuthContext.Provider value={value}>
      <App />
    </AuthContext.Provider>,
  );
}

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: "ok" }),
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("App role-aware navigation", () => {
  it("hides credentials and mutation controls from viewers", () => {
    renderApp("viewer");

    expect(screen.queryByRole("button", { name: "Credentials" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Audit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Profiles" })).toBeNull();
    expect(screen.getByText("viewer-user")).toBeTruthy();
    expect(screen.getByText("viewer")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Topology" })).toBeTruthy();
    expect(screen.getByTestId("inventory").dataset.canManage).toBe("false");
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
  });

  it("shows credentials only to admins", () => {
    renderApp("admin");

    expect(screen.getByRole("button", { name: "Credentials" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Audit" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Profiles" })).toBeTruthy();
    expect(screen.getByTestId("inventory").dataset.canManage).toBe("true");
  });

  it("lets operators manage devices but not credentials", () => {
    renderApp("operator");

    expect(screen.queryByRole("button", { name: "Credentials" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Audit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Profiles" })).toBeNull();
    expect(screen.getByTestId("inventory").dataset.canManage).toBe("true");
  });
});
