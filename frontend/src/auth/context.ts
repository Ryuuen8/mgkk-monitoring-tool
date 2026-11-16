import { createContext, useContext } from "react";
import type { User } from "oidc-client-ts";
import type { AppRole } from "./token";

export type AuthStatus = "loading" | "authenticated" | "anonymous" | "error";

export type AuthContextValue = {
  status: AuthStatus;
  user: User | null;
  role: AppRole;
  error: string | null;
  login: () => void;
  logout: () => void;
};

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
