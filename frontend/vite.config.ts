import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const apiTarget =
    env.VITE_API_PROXY_TARGET?.trim() || "http://localhost:8000";

  return {
    plugins: [react()],
    server: {
      // Bind to IPv4 loopback explicitly. On some Windows setups Node resolves
      // "localhost" to ::1 first and listening on IPv6 fails with EACCES.
      // Port 5273 instead of the usual 5173 because Windows/Hyper-V reserves
      // 5141-5240, so binding 5173 fails with EACCES. Keep this in sync with
      // KEYCLOAK_DEV_ORIGIN and the Keycloak client redirects.
      host: "127.0.0.1",
      port: 5273,
      proxy: {
        "/api": {
          target: apiTarget,
          changeOrigin: true,
          secure: false,
          ws: true,
        },
      },
    },
    test: {
      environment: "jsdom",
      include: ["src/**/*.test.{ts,tsx}"],
    },
  };
});
