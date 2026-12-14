import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import {
  UserManager,
  WebStorageStateStore,
  type User,
} from "oidc-client-ts";
import { AuthContext, type AuthContextValue, type AuthStatus } from "./context";
import { roleFromRoles, rolesFromToken, setAccessToken } from "./token";

const authority = import.meta.env.VITE_OIDC_AUTHORITY as string | undefined;
// Standalone desktop builds have no identity provider; the local user is an admin.
const standaloneMode =
  (import.meta.env.VITE_AUTH_MODE as string | undefined) === "standalone";
const clientId =
  (import.meta.env.VITE_OIDC_CLIENT_ID as string | undefined) ?? "mgkk-web";
const redirectUri =
  (import.meta.env.VITE_OIDC_REDIRECT_URI as string | undefined) ??
  `${window.location.origin}/`;
const postLogoutRedirectUri =
  (import.meta.env.VITE_OIDC_POST_LOGOUT_REDIRECT_URI as string | undefined) ??
  redirectUri;

const userManager = authority && !standaloneMode
  ? new UserManager({
      authority,
      client_id: clientId,
      redirect_uri: redirectUri,
      post_logout_redirect_uri: postLogoutRedirectUri,
      response_type: "code",
      scope: "openid profile email",
      automaticSilentRenew: true,
      loadUserInfo: false,
      monitorSession: false,
      userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    })
  : null;

let initialUser: Promise<User | null> | null = null;

function loadInitialUser(manager: UserManager): Promise<User | null> {
  if (initialUser) return initialUser;
  const returned = new URLSearchParams(window.location.search).has("code");
  initialUser = (returned
    ? manager.signinRedirectCallback()
    : manager.getUser()
  ).then(
    (loaded) => {
      if (returned) {
        window.history.replaceState({}, document.title, window.location.pathname);
      }
      return loaded;
    },
    (reason: unknown) => {
      if (returned) {
        window.history.replaceState({}, document.title, window.location.pathname);
      }
      throw reason;
    },
  );
  return initialUser;
}

function messageFor(error: unknown): string {
  return error instanceof Error ? error.message : "Sign-in failed.";
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [error, setError] = useState<string | null>(null);

  const applyUser = useCallback((next: User | null) => {
    if (next && !next.expired) {
      setAccessToken(next.access_token);
      setUser(next);
      setStatus("authenticated");
    } else {
      setAccessToken(null);
      setUser(null);
      setStatus("anonymous");
    }
  }, []);

  useEffect(() => {
    if (standaloneMode) {
      setAccessToken(null);
      setStatus("authenticated");
      return;
    }

    if (!userManager) {
      setError(
        "Login is not configured. Set VITE_OIDC_AUTHORITY for the web build.",
      );
      setStatus("error");
      return;
    }

    let cancelled = false;
    const manager = userManager;

    const subscriptions = [
      manager.events.addUserLoaded((loaded) => {
        if (!cancelled) applyUser(loaded);
      }),
      manager.events.addUserUnloaded(() => {
        if (!cancelled) applyUser(null);
      }),
      manager.events.addAccessTokenExpired(() => {
        if (!cancelled) applyUser(null);
      }),
      manager.events.addSilentRenewError((reason) => {
        if (cancelled) return;
        setError(messageFor(reason));
        applyUser(null);
      }),
    ];

    void (async () => {
      try {
        const loaded = await loadInitialUser(manager);
        if (!cancelled) applyUser(loaded);
      } catch (reason: unknown) {
        if (!cancelled) {
          setError(messageFor(reason));
          setStatus("error");
        }
      }
    })();

    return () => {
      cancelled = true;
      for (const unsubscribe of subscriptions) unsubscribe();
    };
  }, [applyUser]);

  const login = useCallback(() => {
    if (!userManager) return;
    setError(null);
    userManager.signinRedirect().catch((reason: unknown) => {
      setError(messageFor(reason));
      setStatus("error");
    });
  }, []);

  const logout = useCallback(() => {
    if (!userManager) return;
    userManager.signoutRedirect().catch(async (reason: unknown) => {
      setError(messageFor(reason));
      await userManager.removeUser();
      applyUser(null);
    });
  }, [applyUser]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      role: user
        ? roleFromRoles(rolesFromToken(user.access_token))
        : standaloneMode
          ? "admin"
          : null,
      error,
      login,
      logout,
    }),
    [status, user, error, login, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
