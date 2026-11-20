import { useMemo, useState } from "react";
import type { FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  api,
  errorMessage,
  type CredentialProfile,
  type DiscoveryCandidate,
  type DiscoveryCandidatesPage,
  type DiscoveryRunsPage,
  type DiscoverySubnetsPage,
  type DiscoverySummary,
  type SitesPage,
} from "../api/client";

type Props = {
  canOperate: boolean;
  canManage: boolean;
  onOpenDevice: (id: string) => void;
};

const STATES = [
  "pending",
  "needs_profile",
  "approved",
  "ignored",
  "duplicate",
] as const;

function when(value: string | null): string {
  return value ? new Date(value).toLocaleString() : "—";
}

function credentialNames(candidate: DiscoveryCandidate): string {
  return candidate.credential_profile?.name ?? "None";
}

function DiscoveryQueue({ canOperate, canManage, onOpenDevice }: Props) {
  const queryClient = useQueryClient();
  const [stateFilter, setStateFilter] = useState<string>("pending");
  const [search, setSearch] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const [siteId, setSiteId] = useState("");
  const [cidr, setCidr] = useState("");
  const [credentialIds, setCredentialIds] = useState<number[]>([]);
  const [intervalSeconds, setIntervalSeconds] = useState("3600");
  const [pingRate, setPingRate] = useState("50");
  const [snmpRate, setSnmpRate] = useState("10");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["discovery"] });
  };

  const summaryQuery = useQuery<DiscoverySummary>({
    queryKey: ["discovery", "summary"],
    queryFn: async () => {
      const response = await api.GET("/api/discovery/summary");
      if ("error" in response) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 15_000,
  });

  const subnetsQuery = useQuery<DiscoverySubnetsPage>({
    queryKey: ["discovery", "subnets"],
    queryFn: async () => {
      const response = await api.GET("/api/discovery/subnets", {
        params: { query: { limit: 100 } },
      });
      if ("error" in response) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 30_000,
  });

  const runsQuery = useQuery<DiscoveryRunsPage>({
    queryKey: ["discovery", "runs"],
    queryFn: async () => {
      const response = await api.GET("/api/discovery/runs", {
        params: { query: { limit: 25 } },
      });
      if ("error" in response) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 10_000,
  });

  const candidatesQuery = useQuery<DiscoveryCandidatesPage>({
    queryKey: ["discovery", "candidates", stateFilter, search],
    queryFn: async () => {
      const response = await api.GET("/api/discovery/candidates", {
        params: {
          query: {
            state: stateFilter === "all" ? undefined : stateFilter,
            q: search.trim() || undefined,
            limit: 100,
          },
        },
      });
      if ("error" in response) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 20_000,
  });

  const credentialsQuery = useQuery<CredentialProfile[]>({
    queryKey: ["discovery", "credentials"],
    enabled: canManage,
    queryFn: async () => {
      const response = await api.GET("/api/credential-profiles");
      if ("error" in response) throw new Error(errorMessage(response.error));
      return response.data;
    },
  });

  const sitesQuery = useQuery<SitesPage>({
    queryKey: ["discovery", "sites"],
    enabled: canManage,
    queryFn: async () => {
      const response = await api.GET("/api/sites", {
        params: { query: { limit: 200 } },
      });
      if ("error" in response) throw new Error(errorMessage(response.error));
      return response.data;
    },
  });

  const snmpProfiles = useMemo(
    () =>
      (credentialsQuery.data ?? []).filter(
        (profile) =>
          profile.credential_type === "snmp_v2c" ||
          profile.credential_type === "snmp_v3",
      ),
    [credentialsQuery.data],
  );

  const activeSubnets = useMemo(
    () =>
      new Set(
        (runsQuery.data?.items ?? [])
          .filter((run) => run.status === "queued" || run.status === "running")
          .map((run) => run.subnet_id),
      ),
    [runsQuery.data],
  );

  const toggleCredential = (id: number) => {
    setCredentialIds((current) =>
      current.includes(id)
        ? current.filter((item) => item !== id)
        : [...current, id],
    );
  };

  const createSubnet = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    if (!siteId || !cidr.trim() || credentialIds.length === 0) {
      setError("Choose a site, a CIDR, and at least one SNMP credential profile.");
      return;
    }
    setBusy("create");
    const response = await api.POST("/api/discovery/subnets", {
      body: {
        site_id: Number(siteId),
        cidr: cidr.trim(),
        credential_profile_ids: credentialIds,
        enabled: true,
        scan_interval_seconds: Number(intervalSeconds),
        ping_rate_pps: Number(pingRate),
        snmp_rate_pps: Number(snmpRate),
        ping_timeout_ms: 1000,
        snmp_timeout_seconds: 2,
      },
    });
    setBusy(null);
    if ("error" in response) {
      setError(errorMessage(response.error));
      return;
    }
    setNotice(`Scan target ${response.data.cidr} added.`);
    setCidr("");
    setCredentialIds([]);
    setFormOpen(false);
    refresh();
  };

  const scanSubnet = async (subnetId: number) => {
    setError(null);
    setNotice(null);
    setBusy(`scan-${subnetId}`);
    const response = await api.POST("/api/discovery/subnets/{subnet_id}/scan", {
      params: { path: { subnet_id: subnetId } },
    });
    setBusy(null);
    if ("error" in response) {
      setError(errorMessage(response.error));
      return;
    }
    setNotice("Scan queued. The worker picks it up within one tick.");
    refresh();
  };

  const toggleSubnet = async (subnetId: number, enabled: boolean) => {
    setError(null);
    setBusy(`toggle-${subnetId}`);
    const response = await api.PATCH("/api/discovery/subnets/{subnet_id}", {
      params: { path: { subnet_id: subnetId } },
      body: { enabled },
    });
    setBusy(null);
    if ("error" in response) {
      setError(errorMessage(response.error));
      return;
    }
    refresh();
  };

  const deleteSubnet = async (subnetId: number, label: string) => {
    if (!globalThis.confirm(`Remove discovery target ${label}?`)) return;
    setError(null);
    setBusy(`delete-${subnetId}`);
    const response = await api.DELETE("/api/discovery/subnets/{subnet_id}", {
      params: { path: { subnet_id: subnetId } },
    });
    setBusy(null);
    if ("error" in response) {
      setError(errorMessage(response.error));
      return;
    }
    refresh();
  };

  const cancelRun = async (runId: number) => {
    setError(null);
    setBusy(`cancel-${runId}`);
    const response = await api.POST("/api/discovery/runs/{run_id}/cancel", {
      params: { path: { run_id: runId } },
    });
    setBusy(null);
    if ("error" in response) {
      setError(errorMessage(response.error));
      return;
    }
    refresh();
  };

  const approveCandidate = async (candidateId: number) => {
    setError(null);
    setNotice(null);
    setBusy(`approve-${candidateId}`);
    const response = await api.POST(
      "/api/discovery/candidates/{candidate_id}/approve",
      {
        params: { path: { candidate_id: candidateId } },
        body: {},
      },
    );
    setBusy(null);
    if ("error" in response) {
      setError(errorMessage(response.error));
      return;
    }
    setNotice("Device approved and added to monitoring.");
    refresh();
  };

  const ignoreCandidate = async (candidateId: number) => {
    setError(null);
    setNotice(null);
    setBusy(`ignore-${candidateId}`);
    const response = await api.POST(
      "/api/discovery/candidates/{candidate_id}/ignore",
      {
        params: { path: { candidate_id: candidateId } },
        body: {},
      },
    );
    setBusy(null);
    if ("error" in response) {
      setError(errorMessage(response.error));
      return;
    }
    setNotice("Candidate ignored. It stays in the queue for reference.");
    refresh();
  };

  const loadError =
    summaryQuery.error ??
    subnetsQuery.error ??
    runsQuery.error ??
    candidatesQuery.error;
  const summary = summaryQuery.data;

  return (
    <section className="page-section" aria-labelledby="discovery-title">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            INVENTORY <span> / </span> DISCOVERY
          </p>
          <h1 id="discovery-title">Find devices, review before monitoring.</h1>
          <p className="subtitle">
            Rate-limited ping sweeps and SNMP identity probes. Nothing is
            monitored until an operator approves it.
          </p>
        </div>
        {canManage && (
          <div className="heading-actions">
            <button
              className="button button-primary"
              onClick={() => setFormOpen((open) => !open)}
            >
              {formOpen ? "Close form" : "+ Add scan target"}
            </button>
          </div>
        )}
      </div>

      {summary && (
        <p className="subtitle" aria-label="Discovery summary">
          {summary.subnets} target{summary.subnets === 1 ? "" : "s"} ·{" "}
          {summary.pending} pending · {summary.needs_profile} need a profile ·{" "}
          {summary.duplicate} duplicates · {summary.active_runs} active scan
          {summary.active_runs === 1 ? "" : "s"}
        </p>
      )}

      {error && <p className="banner banner-error">{error}</p>}
      {notice && <p className="banner banner-success">{notice}</p>}
      {loadError && (
        <p className="banner banner-error">
          Discovery data unavailable: {errorMessage(loadError)}
        </p>
      )}

      {formOpen && canManage && (
        <form className="form-card" onSubmit={(event) => void createSubnet(event)}>
          <fieldset>
            <legend>New scan target</legend>
            <div className="form-grid">
              <label className="field">
                <span>Site *</span>
                <select
                  required
                  value={siteId}
                  onChange={(event) => setSiteId(event.target.value)}
                >
                  <option value="">Choose a site</option>
                  {(sitesQuery.data?.items ?? []).map((site) => (
                    <option key={site.id} value={site.id}>
                      {site.code} — {site.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>IPv4 subnet *</span>
                <input
                  required
                  placeholder="192.168.50.0/24"
                  value={cidr}
                  onChange={(event) => setCidr(event.target.value)}
                />
              </label>
              <label className="field">
                <span>Scan interval (seconds)</span>
                <input
                  type="number"
                  min={60}
                  max={604800}
                  value={intervalSeconds}
                  onChange={(event) => setIntervalSeconds(event.target.value)}
                />
              </label>
              <label className="field">
                <span>Ping rate (packets/s)</span>
                <input
                  type="number"
                  min={1}
                  max={1000}
                  value={pingRate}
                  onChange={(event) => setPingRate(event.target.value)}
                />
              </label>
              <label className="field">
                <span>SNMP rate (requests/s)</span>
                <input
                  type="number"
                  min={1}
                  max={1000}
                  value={snmpRate}
                  onChange={(event) => setSnmpRate(event.target.value)}
                />
              </label>
            </div>
            <fieldset>
              <legend>SNMP credentials, in try order *</legend>
              {snmpProfiles.length === 0 ? (
                <p className="muted">
                  Create an SNMP v2c or v3 credential profile first.
                </p>
              ) : (
                snmpProfiles.map((profile) => (
                  <label className="field field-checkbox" key={profile.id}>
                    <input
                      type="checkbox"
                      checked={credentialIds.includes(profile.id)}
                      onChange={() => toggleCredential(profile.id)}
                    />
                    <span>
                      {profile.name} ({profile.credential_type})
                    </span>
                  </label>
                ))
              )}
            </fieldset>
            <div className="form-actions">
              <button
                className="button button-primary"
                type="submit"
                disabled={busy === "create"}
              >
                Save scan target
              </button>
              <button
                className="button button-quiet"
                type="button"
                onClick={() => setFormOpen(false)}
              >
                Cancel
              </button>
            </div>
          </fieldset>
        </form>
      )}

      <div className="section-heading">
        <h2>Scan targets</h2>
        <span className="service-count">
          {(subnetsQuery.data?.total ?? 0).toString().padStart(2, "0")} SUBNETS
        </span>
      </div>
      {subnetsQuery.isPending ? (
        <p className="muted">Loading scan targets…</p>
      ) : (subnetsQuery.data?.items.length ?? 0) === 0 ? (
        <p className="muted">
          No scan targets yet. Add a lab subnet to start discovery.
        </p>
      ) : (
        <div className="table-wrap">
          <table className="device-table">
            <thead>
              <tr>
                <th>Subnet</th>
                <th>Site</th>
                <th>Schedule</th>
                <th>Limits</th>
                <th>Credentials</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {subnetsQuery.data?.items.map((subnet) => (
                <tr key={subnet.id}>
                  <td className="mono">{subnet.cidr}</td>
                  <td>{subnet.site.code}</td>
                  <td>
                    {subnet.enabled
                      ? `Every ${subnet.scan_interval_seconds}s`
                      : "Manual only"}
                  </td>
                  <td className="mono">
                    {subnet.ping_rate_pps} ping/s · {subnet.snmp_rate_pps} snmp/s
                  </td>
                  <td>
                    {subnet.credentials
                      .map((entry) => entry.credential_profile.name)
                      .join(", ")}
                  </td>
                  <td>
                    <div className="row-actions">
                      {canOperate && (
                        <button
                          className="button button-small"
                          disabled={
                            busy === `scan-${subnet.id}` ||
                            activeSubnets.has(subnet.id)
                          }
                          onClick={() => void scanSubnet(subnet.id)}
                          type="button"
                        >
                          {activeSubnets.has(subnet.id) ? "Scanning…" : "Scan now"}
                        </button>
                      )}
                      {canManage && (
                        <button
                          className="button button-quiet button-small"
                          disabled={busy === `toggle-${subnet.id}`}
                          onClick={() => void toggleSubnet(subnet.id, !subnet.enabled)}
                          type="button"
                        >
                          {subnet.enabled ? "Disable" : "Enable"}
                        </button>
                      )}
                      {canManage && (
                        <button
                          className="button button-quiet button-small"
                          disabled={busy === `delete-${subnet.id}`}
                          onClick={() => void deleteSubnet(subnet.id, subnet.cidr)}
                          type="button"
                        >
                          Remove
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="section-heading">
        <h2>Review queue</h2>
        <span className="service-count">
          {(candidatesQuery.data?.total ?? 0).toString().padStart(2, "0")}{" "}
          CANDIDATES
        </span>
      </div>
      <div className="discovery-filters">
        <label className="field">
          <span>State</span>
          <select
            value={stateFilter}
            onChange={(event) => setStateFilter(event.target.value)}
          >
            <option value="all">All states</option>
            {STATES.map((state) => (
              <option key={state} value={state}>
                {state.replace("_", " ")}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Search</span>
          <input
            placeholder="IP, sysName, or MAC"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
      </div>
      {candidatesQuery.isPending ? (
        <p className="muted">Loading candidates…</p>
      ) : (candidatesQuery.data?.items.length ?? 0) === 0 ? (
        <p className="muted">
          Nothing in this state. Run a scan or widen the filter.
        </p>
      ) : (
        <div className="table-wrap">
          <table className="device-table">
            <thead>
              <tr>
                <th>Address</th>
                <th>Identity</th>
                <th>Profile</th>
                <th>State</th>
                <th>Last seen</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {candidatesQuery.data?.items.map((candidate) => (
                <tr key={candidate.id}>
                  <td className="mono">{candidate.ip_address}</td>
                  <td>
                    <span className="device-name">
                      {candidate.sys_name ?? "Unknown"}
                    </span>
                    <span className="muted">
                      {[candidate.vendor, candidate.model]
                        .filter(Boolean)
                        .join(" ") || "No vendor identity"}
                    </span>
                  </td>
                  <td className="mono">
                    {candidate.detected_profile ?? "—"}
                    {candidate.detected_profile &&
                      !candidate.profile_matched &&
                      " (baseline)"}
                  </td>
                  <td>
                    <span className={`state-chip state-${candidate.state}`}>
                      {candidate.state.replace("_", " ")}
                    </span>
                  </td>
                  <td>{when(candidate.last_seen_at)}</td>
                  <td>
                    <div className="row-actions">
                      {candidate.device_id !== null && (
                        <button
                          className="link-button"
                          onClick={() =>
                            onOpenDevice(String(candidate.device_id))
                          }
                          type="button"
                        >
                          Open device
                        </button>
                      )}
                      {canOperate &&
                        candidate.state !== "approved" &&
                        candidate.device_id === null && (
                          <>
                            <button
                              className="button button-small"
                              disabled={busy === `approve-${candidate.id}`}
                              onClick={() => void approveCandidate(candidate.id)}
                              type="button"
                            >
                              Approve
                            </button>
                            <button
                              className="button button-quiet button-small"
                              disabled={busy === `ignore-${candidate.id}`}
                              onClick={() => void ignoreCandidate(candidate.id)}
                              type="button"
                            >
                              Ignore
                            </button>
                          </>
                        )}
                      <span className="muted" title="SNMP credential used">
                        {credentialNames(candidate)}
                      </span>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="section-heading">
        <h2>Recent scans</h2>
        <span className="service-count">
          {(runsQuery.data?.total ?? 0).toString().padStart(2, "0")} RUNS
        </span>
      </div>
      {runsQuery.isPending ? (
        <p className="muted">Loading scans…</p>
      ) : (runsQuery.data?.items.length ?? 0) === 0 ? (
        <p className="muted">No scans have run yet.</p>
      ) : (
        <div className="table-wrap">
          <table className="device-table">
            <thead>
              <tr>
                <th>Subnet</th>
                <th>Status</th>
                <th>Hosts</th>
                <th>SNMP</th>
                <th>Candidates</th>
                <th>Requested by</th>
                <th>Started</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {runsQuery.data?.items.map((run) => (
                <tr key={run.id}>
                  <td className="mono">{run.cidr}</td>
                  <td>
                    <span className={`state-chip state-${run.status}`}>
                      {run.status}
                    </span>
                    {run.error && <span className="muted"> {run.error}</span>}
                  </td>
                  <td>{run.responsive_hosts}/{run.total_hosts}</td>
                  <td>{run.snmp_hosts}</td>
                  <td>{run.candidate_count}</td>
                  <td>{run.requested_by ?? "—"}</td>
                  <td>{when(run.started_at)}</td>
                  <td>
                    {canOperate &&
                      (run.status === "queued" || run.status === "running") && (
                        <button
                          className="button button-quiet button-small"
                          disabled={busy === `cancel-${run.id}`}
                          onClick={() => void cancelRun(run.id)}
                          type="button"
                        >
                          Cancel
                        </button>
                      )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default DiscoveryQueue;
