import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import {
  api,
  errorMessage,
  formatTimestamp,
  type AuditLogEntry,
} from "../api/client";

const PAGE_SIZE = 50;

type Filters = { actor: string; action: string };

type AuditPage = {
  items: AuditLogEntry[];
  total: number;
};

function AuditLog() {
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [filters, setFilters] = useState<Filters>({ actor: "", action: "" });
  const [page, setPage] = useState(0);

  const auditQuery = useQuery<AuditPage>({
    queryKey: ["audit-log", filters, page],
    queryFn: async () => {
      const response = await api.GET("/api/v1/audit-log", {
        params: {
          query: {
            actor: filters.actor || undefined,
            action: filters.action || undefined,
            limit: PAGE_SIZE,
            offset: page * PAGE_SIZE,
          },
        },
      });
      if ("error" in response) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 30_000,
  });

  const applyFilters = (event: FormEvent) => {
    event.preventDefault();
    setFilters({ actor: actor.trim(), action: action.trim() });
    setPage(0);
  };

  const total = auditQuery.data?.total ?? 0;
  const items = auditQuery.data?.items ?? [];
  const firstRow = total === 0 ? 0 : page * PAGE_SIZE + 1;
  const lastRow = Math.min((page + 1) * PAGE_SIZE, total);

  return (
    <section className="page-section">
      <div className="intro">
        <p className="eyebrow">
          ADMINISTRATION <span> / </span> AUDIT LOG
        </p>
        <h1>Who changed what.</h1>
        <p className="subtitle">
          Append-only record of inventory, credential, profile, alert, and
          maintenance changes. Secrets are never stored here.
        </p>
      </div>

      <form className="inventory-filters audit-filters" onSubmit={applyFilters}>
        <label>
          Actor
          <input
            value={actor}
            onChange={(event) => setActor(event.target.value)}
            placeholder="username"
          />
        </label>
        <label>
          Action
          <input
            value={action}
            onChange={(event) => setAction(event.target.value)}
            placeholder="device.create"
          />
        </label>
        <button className="button" type="submit">
          Apply filters
        </button>
      </form>

      {auditQuery.isPending ? (
        <p className="muted">Loading audit entries…</p>
      ) : auditQuery.error ? (
        <p className="banner banner-error">
          Audit log unavailable: {errorMessage(auditQuery.error)}
        </p>
      ) : items.length === 0 ? (
        <p className="muted">No audit entries match the current filters.</p>
      ) : (
        <>
          <div className="table-wrap">
            <table className="device-table">
              <thead>
                <tr>
                  <th>When</th>
                  <th>Actor</th>
                  <th>Action</th>
                  <th>Target</th>
                  <th>Summary</th>
                </tr>
              </thead>
              <tbody>
                {items.map((entry) => (
                  <tr key={entry.id}>
                    <td className="mono">{formatTimestamp(entry.created_at)}</td>
                    <td>
                      {entry.actor_username}
                      <span className="device-host">{entry.actor_role}</span>
                    </td>
                    <td className="mono">{entry.action}</td>
                    <td className="mono">
                      {entry.target_type}
                      {entry.target_id ? ` · ${entry.target_id}` : ""}
                    </td>
                    <td>
                      {entry.summary}
                      {Object.keys(entry.details).length > 0 && (
                        <span className="device-host">
                          {JSON.stringify(entry.details)}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="pagination">
            <span className="muted">
              {firstRow}–{lastRow} of {total}
              {auditQuery.isFetching ? " · updating" : ""}
            </span>
            <div className="pagination-actions">
              <button
                className="button"
                disabled={page === 0}
                onClick={() => setPage((current) => Math.max(0, current - 1))}
              >
                Previous
              </button>
              <button
                className="button"
                disabled={lastRow >= total}
                onClick={() => setPage((current) => current + 1)}
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </section>
  );
}

export default AuditLog;
