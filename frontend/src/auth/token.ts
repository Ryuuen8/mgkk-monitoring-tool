export type AppRole = "admin" | "operator" | "viewer" | null;

const RANK: Record<Exclude<AppRole, null>, number> = {
  viewer: 1,
  operator: 2,
  admin: 3,
};

let accessToken: string | null = null;

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

export function getAccessToken(): string | null {
  return accessToken;
}

/** Reads realm roles from the access token; the API remains the authority. */
export function rolesFromToken(token: string | null): string[] {
  if (!token) return [];
  const payload = token.split(".")[1];
  if (!payload) return [];
  try {
    const normalized = payload.replaceAll("-", "+").replaceAll("_", "/");
    const padded = normalized.padEnd(
      normalized.length + ((4 - (normalized.length % 4)) % 4),
      "=",
    );
    const claims = JSON.parse(atob(padded)) as {
      realm_access?: { roles?: unknown };
    };
    const roles = claims.realm_access?.roles;
    return Array.isArray(roles)
      ? roles.filter((role): role is string => typeof role === "string")
      : [];
  } catch {
    return [];
  }
}

export function roleFromRoles(roles: readonly string[]): AppRole {
  if (roles.includes("admin")) return "admin";
  if (roles.includes("operator")) return "operator";
  if (roles.includes("viewer")) return "viewer";
  return null;
}

export function hasRole(
  role: AppRole,
  minimum: Exclude<AppRole, null>,
): boolean {
  return role !== null && RANK[role] >= RANK[minimum];
}
