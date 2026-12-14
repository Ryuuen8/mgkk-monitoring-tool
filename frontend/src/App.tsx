import { lazy, Suspense, useEffect, useState } from "react";
import { useAuth } from "./auth/context";
import AlertsCenter from "./components/AlertsCenter";
import AuditLog from "./components/AuditLog";
import CredentialProfiles from "./components/CredentialProfiles";
import DeviceFormV1 from "./components/DeviceFormV1";
import DeviceInventoryV1 from "./components/DeviceInventoryV1";
import DiscoveryQueue from "./components/DiscoveryQueue";
import ProfileCoverage from "./components/ProfileCoverage";
import ProfilesAdmin from "./components/ProfilesAdmin";
import UiGuide from "./components/UiGuide";

const DeviceDetailV1 = lazy(() => import("./components/DeviceDetailV1"));
const OverviewDashboard = lazy(() => import("./components/OverviewDashboard"));
const TopologyMap = lazy(() => import("./components/TopologyMap"));

type Tab =
  | "overview"
  | "devices"
  | "topology"
  | "discovery"
  | "alerts"
  | "credentials"
  | "audit"
  | "profiles"
  | "coverage"
  | "guide";

type DeviceRoute =
  | { view: "list" }
  | { view: "add" }
  | { view: "edit"; id: string }
  | { view: "detail"; id: string };

type ApiStatus = "checking" | "online" | "offline";

const NAV_ICONS: Record<Tab, string[]> = {
  overview: ["M3 12h4l3-8 4 16 3-8h4"],
  devices: ["M4 4h16v12H4z", "M9 20h6", "M12 16v4"],
  topology: [
    "M12 8a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
    "M5 21a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
    "M19 21a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
    "M10.5 7.5 6.5 16",
    "M13.5 7.5l4 8.5",
  ],
  discovery: ["M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14z", "M20 20l-4-4", "M11 8v6", "M8 11h6"],
  alerts: ["M12 3l9 16H3L12 3z", "M12 9v4", "M12 16.5h.01"],
  credentials: [
    "M15.5 7.5a3.5 3.5 0 1 1-2.9 5.4L5 20.5H3v-2.5l7.6-7.6A3.5 3.5 0 0 1 15.5 7.5z",
    "M16 8h.01",
  ],
  audit: ["M7 3h8l4 4v14H5V3h2z", "M15 3v4h4", "M8.5 12h7", "M8.5 16h4"],
  profiles: ["M4 7h10", "M18 7h2", "M14 5v4", "M4 17h4", "M12 17h8", "M8 15v4"],
  coverage: ["M12 3l7 3v5c0 4.4-2.9 7.4-7 9-4.1-1.6-7-4.6-7-9V6l7-3z", "M9 11.5l2 2 4-4"],
  guide: ["M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5v-16z", "M4 18.5A2.5 2.5 0 0 1 6.5 16H20", "M8 7h7"],
};

function NavIcon({ name }: { name: Tab }) {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      focusable="false"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth="1.6"
      viewBox="0 0 24 24"
    >
      {NAV_ICONS[name].map((d) => (
        <path d={d} key={d} />
      ))}
    </svg>
  );
}

function App() {
  const { user, role, logout } = useAuth();
  const [activeTab, setActiveTab] = useState<Tab>("devices");
  const [route, setRoute] = useState<DeviceRoute>({ view: "list" });
  const [refreshToken, setRefreshToken] = useState(0);
  const [apiStatus, setApiStatus] = useState<ApiStatus>("checking");
  const [sidebarOpen, setSidebarOpen] = useState(true);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    if (window.matchMedia("(max-width: 900px)").matches) {
      setSidebarOpen(false);
    }
  }, []);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSidebarOpen(false);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  useEffect(() => {
    const controller = new AbortController();

    fetch("/api/health", { signal: controller.signal })
      .then((response) => {
        if (!response.ok) {
          throw new Error(`Health check returned ${response.status}`);
        }
        return response.json() as Promise<{ status: string }>;
      })
      .then((result) =>
        setApiStatus(result.status === "ok" ? "online" : "offline"),
      )
      .catch((error: unknown) => {
        if (error instanceof Error && error.name === "AbortError") return;
        setApiStatus("offline");
      });

    return () => controller.abort();
  }, []);

  const showDevices = () => {
    setActiveTab("devices");
    setRoute({ view: "list" });
  };

  const handleSaved = (id: string) => {
    setRefreshToken((token) => token + 1);
    setRoute({ view: "detail", id });
  };

  const handleDeleted = () => {
    setRefreshToken((token) => token + 1);
    setRoute({ view: "list" });
  };

  const statusLabel = {
    checking: "Checking",
    online: "Operational",
    offline: "Unavailable",
  }[apiStatus];
  const isAdmin = role === "admin";
  const canOperate = role === "admin" || role === "operator";
  // A standalone (single-PC) build runs without an identity provider, so there
  // is no account to sign out from.
  const canSignOut = Boolean(user);
  const username =
    (user?.profile.preferred_username as string | undefined) ??
    (user?.profile.name as string | undefined) ??
    "Local operator";

  const navGroups: { title: string; items: [Tab, string][] }[] = [
    {
      title: "Monitoring",
      items: [
        ["overview", "Overview"],
        ["devices", "Devices"],
        ["topology", "Topology"],
        ["discovery", "Discovery"],
        ["alerts", "Alerts"],
        ["coverage", "Coverage"],
      ],
    },
    ...(isAdmin
      ? [
          {
            title: "Administration",
            items: [
              ["credentials", "Credentials"],
              ["audit", "Audit"],
              ["profiles", "Profiles"],
            ] as [Tab, string][],
          },
        ]
      : []),
    { title: "Reference", items: [["guide", "Guide"]] },
  ];

  const selectTab = (key: Tab) => {
    if (key === "devices") showDevices();
    else setActiveTab(key);
    if (
      typeof window.matchMedia === "function" &&
      window.matchMedia("(max-width: 900px)").matches
    ) {
      setSidebarOpen(false);
    }
  };

  if (!role) {
    return (
      <main className="auth-screen">
        <p className="eyebrow">MGKK / MONITOR</p>
        <h1>No monitoring role assigned</h1>
        <p className="subtitle">
          Your account signed in, but it is not in MGKK-Admins,
          MGKK-Operators, or MGKK-Viewers. Ask an administrator to add you to a
          group.
        </p>
        {canSignOut && (
          <button className="button" onClick={logout} type="button">
            Sign out
          </button>
        )}
      </main>
    );
  }

  return (
    <main className="dashboard">
      <header className="topbar">
        <div className="topbar-left">
          <button
            className={`menu-toggle ${sidebarOpen ? "menu-toggle-open" : ""}`}
            onClick={() => setSidebarOpen((v) => !v)}
            aria-label={sidebarOpen ? "Close navigation" : "Open navigation"}
            aria-expanded={sidebarOpen}
            aria-controls="app-sidebar"
            type="button"
          >
            <span />
            <span />
            <span />
          </button>
          <a
            className="brand"
            href="/"
            aria-label="MGKK Monitoring home"
            onClick={(event) => {
              event.preventDefault();
              setActiveTab("overview");
            }}
          >
            <span className="brand-mark">M</span>
            <span>
              MGKK<span className="brand-light"> / MONITOR</span>
            </span>
          </a>
        </div>
        <div className="topbar-account">
          <span className="environment">
            <span className="environment-dot" /> NETWORK OPERATIONS
          </span>
          <span className="account">
            <span className="account-name">{username}</span>
            <span className={`role-badge role-${role}`}>{role}</span>
          </span>
          {canSignOut && (
            <button
              className="button button-quiet"
              onClick={logout}
              type="button"
            >
              Sign out
            </button>
          )}
        </div>
      </header>

      <div className={`app-body ${sidebarOpen ? "sidebar-open" : "sidebar-closed"}`}>
        <button
          className="sidebar-scrim"
          onClick={() => setSidebarOpen(false)}
          aria-label="Close navigation"
          tabIndex={-1}
          type="button"
        />
        <aside
          id="app-sidebar"
          className="sidebar"
          aria-label="Dashboard sections"
          inert={!sidebarOpen}
        >
          <div className="sidebar-scroll">
            {navGroups.map((group) => (
              <div className="sidebar-group" key={group.title}>
                <p className="sidebar-group-title">{group.title}</p>
                {group.items.map(([key, label]) => (
                  <button
                    key={key}
                    className={`sidebar-item ${activeTab === key ? "sidebar-active" : ""}`}
                    onClick={() => selectTab(key)}
                    type="button"
                  >
                    <NavIcon name={key} />
                    <span>{label}</span>
                  </button>
                ))}
              </div>
            ))}
          </div>
          <div className="sidebar-footer">
            <span className={`sidebar-footer-dot status-${apiStatus}`} />
            <span>
              <strong>API {statusLabel}</strong>
              <span>MGKK Monitor · v0.1</span>
            </span>
          </div>
        </aside>

        <div className="app-content">
          {activeTab === "overview" && (
            <Suspense
              fallback={
                <section className="page-section muted">
                  Loading dashboard…
                </section>
              }
            >
              <OverviewDashboard
                apiStatus={apiStatus}
                onOpenDevice={(id) => {
                  setActiveTab("devices");
                  setRoute({ view: "detail", id });
                }}
                onDevices={showDevices}
                onAlerts={() => setActiveTab("alerts")}
              />
            </Suspense>
          )}

      {activeTab === "devices" && (
        <>
          {route.view === "list" && (
            <DeviceInventoryV1
              refreshToken={refreshToken}
              canManage={canOperate}
              onAdd={() => setRoute({ view: "add" })}
              onOpen={(id) => setRoute({ view: "detail", id })}
              onEdit={(id) => setRoute({ view: "edit", id })}
              onDeleted={handleDeleted}
            />
          )}
          {route.view === "add" && canOperate && (
            <DeviceFormV1
              onSaved={handleSaved}
              onCancel={() => setRoute({ view: "list" })}
            />
          )}

          {route.view === "edit" && canOperate && (
            <DeviceFormV1
              deviceId={route.id}
              onSaved={handleSaved}
              onCancel={() => setRoute({ view: "detail", id: route.id })}
            />
          )}

          {route.view === "detail" && (
            <Suspense
              fallback={<section className="page-section muted">Loading chart…</section>}
            >
              <DeviceDetailV1
                deviceId={route.id}
                canManage={canOperate}
                onBack={() => setRoute({ view: "list" })}
                onEdit={(id) => setRoute({ view: "edit", id })}
                onCoverage={() => setActiveTab("coverage")}
              />
            </Suspense>
          )}
        </>
      )}
      {activeTab === "topology" && (
        <Suspense
          fallback={<section className="page-section muted">Loading map…</section>}
        >
          <TopologyMap
            onOpenDevice={(id) => {
              setActiveTab("devices");
              setRoute({ view: "detail", id });
            }}
          />
        </Suspense>
      )}
      {activeTab === "discovery" && (
        <DiscoveryQueue
          canOperate={canOperate}
          canManage={isAdmin}
          onOpenDevice={(id) => {
            setActiveTab("devices");
            setRoute({ view: "detail", id });
          }}
        />
      )}
      {activeTab === "alerts" && (
        <AlertsCenter
          canOperate={canOperate}
          onOpenDevice={(id) => {
            setActiveTab("devices");
            setRoute({ view: "detail", id });
          }}
        />
      )}
      {activeTab === "credentials" && isAdmin && (
        <CredentialProfiles onDevices={showDevices} />
      )}
      {activeTab === "audit" && isAdmin && <AuditLog />}
      {activeTab === "profiles" && isAdmin && <ProfilesAdmin />}
      {activeTab === "coverage" && (
        <ProfileCoverage
          onOpenDevice={(id) => {
            setActiveTab("devices");
            setRoute({ view: "detail", id });
          }}
        />
      )}
      {activeTab === "guide" && (
        <UiGuide
          canManage={canOperate}
          canManageCredentials={isAdmin}
          onDevices={showDevices}
          onAddDevice={() => {
            setActiveTab("devices");
            setRoute({ view: "add" });
          }}
          onCredentials={() => setActiveTab("credentials")}
          onTopology={() => setActiveTab("topology")}
          onDiscovery={() => setActiveTab("discovery")}
          onAlerts={() => setActiveTab("alerts")}
          onCoverage={() => setActiveTab("coverage")}
          onProfiles={() => setActiveTab("profiles")}
          onAudit={() => setActiveTab("audit")}
        />
      )}

      </div>

      </div>
    </main>
  );
}

export default App;
