import { describe, expect, it } from "vitest";
import { getAccessToken, hasRole, roleFromRoles, rolesFromToken, setAccessToken } from "./token";

function tokenWithRoles(roles: string[]): string {
  const payload = btoa(JSON.stringify({ realm_access: { roles } }))
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replaceAll("=", "");
  return `header.${payload}.signature`;
}

describe("token roles", () => {
  it("reads realm roles from the access token", () => {
    expect(rolesFromToken(tokenWithRoles(["operator", "offline_access"]))).toEqual([
      "operator",
      "offline_access",
    ]);
    expect(rolesFromToken(null)).toEqual([]);
    expect(rolesFromToken("not-a-jwt")).toEqual([]);
  });

  it("picks the highest known role", () => {
    expect(roleFromRoles(["viewer", "admin"])).toBe("admin");
    expect(roleFromRoles(["operator", "viewer"])).toBe("operator");
    expect(roleFromRoles(["viewer"])).toBe("viewer");
    expect(roleFromRoles(["offline_access"])).toBeNull();
  });

  it("enforces the role hierarchy", () => {
    expect(hasRole("admin", "operator")).toBe(true);
    expect(hasRole("operator", "admin")).toBe(false);
    expect(hasRole("viewer", "viewer")).toBe(true);
    expect(hasRole(null, "viewer")).toBe(false);
  });

  it("keeps the latest access token for API and WebSocket clients", () => {
    setAccessToken("token-1");
    expect(getAccessToken()).toBe("token-1");
    setAccessToken(null);
    expect(getAccessToken()).toBeNull();
  });
});
