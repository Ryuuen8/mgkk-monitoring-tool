import type { ReactNode } from "react";
import { useAuth } from "./context";

/** Blocks the dashboard until Keycloak has authenticated the browser. */
export function AuthGate({ children }: { children: ReactNode }) {
  const { status, error, login } = useAuth();

  if (status === "loading") {
    return (
      <main className="auth-screen">
        <p className="eyebrow">MGKK / MONITOR</p>
        <h1>Checking your session…</h1>
      </main>
    );
  }

  if (status === "authenticated") return <>{children}</>;

  return (
    <main className="auth-screen">
      <p className="eyebrow">MGKK / MONITOR</p>
      <h1>Network operations sign-in</h1>
      <p className="subtitle">
        Use your Active Directory account through Keycloak. Access is limited by
        your assigned monitoring role.
      </p>
      {error && (
        <p className="banner banner-error" role="alert">
          {error}
        </p>
      )}
      <button className="button button-primary" onClick={login} type="button">
        Sign in with Keycloak
      </button>
    </main>
  );
}
