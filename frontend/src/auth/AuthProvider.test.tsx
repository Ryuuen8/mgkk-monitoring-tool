import { StrictMode } from "react";
import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { User } from "oidc-client-ts";

const mocks = vi.hoisted(() => {
  const unsubscribe = () => undefined;
  return {
    signinRedirectCallback: vi.fn(),
    getUser: vi.fn(),
    addUserLoaded: vi.fn(() => unsubscribe),
    addUserUnloaded: vi.fn(() => unsubscribe),
    addAccessTokenExpired: vi.fn(() => unsubscribe),
    addSilentRenewError: vi.fn(() => unsubscribe),
  };
});

vi.mock("oidc-client-ts", () => ({
  UserManager: class {
    events = {
      addUserLoaded: mocks.addUserLoaded,
      addUserUnloaded: mocks.addUserUnloaded,
      addAccessTokenExpired: mocks.addAccessTokenExpired,
      addSilentRenewError: mocks.addSilentRenewError,
    };
    signinRedirectCallback = mocks.signinRedirectCallback;
    getUser = mocks.getUser;
  },
  WebStorageStateStore: class {},
}));

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  window.history.replaceState({}, "", "/");
});

describe("AuthProvider callback", () => {
  it("redeems the authorization code once under StrictMode", async () => {
    vi.resetModules();
    vi.stubEnv("VITE_OIDC_AUTHORITY", "https://auth.example/realms/test");
    window.history.replaceState({}, "", "/?code=one-time&state=state");
    mocks.signinRedirectCallback.mockResolvedValue({
      expired: false,
      access_token: "header.payload.signature",
    } as User);
    mocks.getUser.mockResolvedValue(null);
    mocks.signinRedirectCallback.mockClear();

    const { AuthProvider } = await import("./AuthProvider");
    render(
      <StrictMode>
        <AuthProvider>
          <div>signed in</div>
        </AuthProvider>
      </StrictMode>,
    );

    await waitFor(() =>
      expect(mocks.signinRedirectCallback).toHaveBeenCalledTimes(1),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mocks.signinRedirectCallback).toHaveBeenCalledTimes(1);
    expect(window.location.search).toBe("");
  });
});
