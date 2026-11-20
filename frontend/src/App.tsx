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

function App() {
  const { user, role, logout } = useAuth();
  const [activeTab, setActiveTab] = useState<Tab>("devices");
  const [route, setRoute] = useState<DeviceRoute>({ view: "list" });
  const [refreshToken, setRefreshToken] = useState(0);
  const [apiStatus, setApiStatus] = useState<ApiStatus>("checking");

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
  const username =
    (user?.profile.preferred_username as string | undefined) ??
    (user?.profile.name as string | undefined) ??
    "Signed in";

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
        <button className="button" onClick={logout} type="button">
          Sign out
        </button>
      </main>
    );
  }

  return (
    <main className="dashboard">
      <header className="topbar">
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
        <div className="topbar-account">
          <span className="environment">
            <span className="environment-dot" /> NETWORK OPERATIONS
          </span>
          <span className="account">
            <span className="account-name">{username}</span>
            <span className={`role-badge role-${role}`}>{role}</span>
          </span>
          <button className="button button-quiet" onClick={logout} type="button">
            Sign out
          </button>
        </div>
      </header>

      <nav className="tabs" aria-label="Dashboard tabs">
        <button
          className={`tab ${activeTab === "overview" ? "tab-active" : ""}`}
          onClick={() => setActiveTab("overview")}
        >
          Overview
        </button>
        <button
          className={`tab ${activeTab === "devices" ? "tab-active" : ""}`}
          onClick={showDevices}
        >
          Devices
        </button>
        <button
          className={`tab ${activeTab === "topology" ? "tab-active" : ""}`}
          onClick={() => setActiveTab("topology")}
        >
          Topology
        </button>
        <button
          className={`tab ${activeTab === "discovery" ? "tab-active" : ""}`}
          onClick={() => setActiveTab("discovery")}
        >
          Discovery
        </button>
        <button
          className={`tab ${activeTab === "alerts" ? "tab-active" : ""}`}
          onClick={() => setActiveTab("alerts")}
        >
          Alerts
        </button>
        {isAdmin && (
          <button
            className={`tab ${activeTab === "credentials" ? "tab-active" : ""}`}
            onClick={() => setActiveTab("credentials")}
          >
            Credentials
          </button>
        )}
        {isAdmin && (
          <button
            className={`tab ${activeTab === "audit" ? "tab-active" : ""}`}
            onClick={() => setActiveTab("audit")}
          >
            Audit
          </button>
        )}
        {isAdmin && (
          <button
            className={`tab ${activeTab === "profiles" ? "tab-active" : ""}`}
            onClick={() => setActiveTab("profiles")}
          >
            Profiles
          </button>
        )}
        <button
          className={`tab ${activeTab === "coverage" ? "tab-active" : ""}`}
          onClick={() => setActiveTab("coverage")}
        >
          Coverage
        </button>
        <button
          className={`tab ${activeTab === "guide" ? "tab-active" : ""}`}
          onClick={() => setActiveTab("guide")}
        >
          Guide
        </button>
      </nav>

      {activeTab === "overview" && (
        <section className="page-section">
          <div className="intro">
            <p className="eyebrow">
              OPERATIONS CENTER <span> / </span> OVERVIEW
            </p>
            <h1>Monitoring, at a glance.</h1>
            <p className="subtitle">
              A live view of your monitoring platform services.
            </p>
          </div>

          <div className="service-section" aria-labelledby="services-title">
            <div className="section-heading">
              <h2 id="services-title">Core services</h2>
              <span className="service-count">02 SERVICES</span>
            </div>

            <article className="service-card">
              <div className="service-icon" aria-hidden="true">
                API
              </div>
              <div className="service-info">
                <h3>Monitoring API</h3>
                <p>Inventory, device status and Prometheus chart data</p>
              </div>
              <div className={`status status-${apiStatus}`}>
                <span className="status-dot" />
                {statusLabel}
              </div>
            </article>

            <article className="service-card">
              <div className="service-icon" aria-hidden="true">
                POLL
              </div>
              <div className="service-info">
                <h3>Device poller</h3>
                <p>
                  ICMP, SNMPv2c and MikroTik RouterOS HTTPS checks
                </p>
              </div>
              <button className="button" onClick={showDevices}>
                View devices
              </button>
            </article>
          </div>
        </section>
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
        />
      )}

      <footer>
        <span>MGKK MONITORING</span>
        <span>
          CONNECTED SERVICES <b>02</b>
        </span>
      </footer>
    </main>
  );
}

export default App;
