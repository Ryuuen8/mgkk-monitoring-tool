import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  api,
  errorMessage,
  formatCollector,
  formatLatency,
  formatOsFamily,
  OS_FAMILIES,
  showsPacketLoss,
  type CollectorV1,
  type DeviceV1,
  type DeviceV1Status,
  type OsFamily,
  type SiteV1,
} from "../api/client";
import { useLiveEvents } from "../hooks/useLiveEvents";

const PAGE_SIZE = 8;

type Props = {
  refreshToken: number;
  canManage: boolean;
  onAdd: () => void;
  onOpen: (id: string) => void;
  onEdit: (id: string) => void;
  onDeleted: () => void;
};

function DeviceInventoryV1({
  refreshToken,
  canManage,
  onAdd,
  onOpen,
  onEdit,
  onDeleted,
}: Props) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [collectorFilter, setCollectorFilter] = useState<CollectorV1 | "">("");
  const [osFilter, setOsFilter] = useState<OsFamily | "">("");
  const [statusFilter, setStatusFilter] = useState<"all" | "up" | "down">("all");
  const [page, setPage] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<DeviceV1 | null>(null);
  const queryClient = useQueryClient();

  useLiveEvents((event) => {
    if (event.type !== "device_status" || !event.device_id) return;
    const deviceId = event.device_id;
    queryClient.setQueryData<Record<string, DeviceV1Status>>(
      ["v1-device-status"],
      (previous) => ({
        ...previous,
        [deviceId]: {
          device_id: deviceId,
          name: event.device ?? previous?.[deviceId]?.name ?? "",
          up: Boolean(event.up),
          latency_ms: event.latency_ms ?? null,
          packet_loss_percent: event.packet_loss_percent ?? null,
          last_seen_at: event.timestamp ?? previous?.[deviceId]?.last_seen_at ?? null,
        },
      }),
    );
  });

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQuery(search.trim());
      setPage(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const devicesQuery = useQuery({
    queryKey: ["v1-devices", refreshToken, page, query, collectorFilter, osFilter],
    queryFn: async () => {
      const [devices, sites] = await Promise.all([
        api.GET("/api/v1/devices", {
          params: {
            query: {
              limit: PAGE_SIZE,
              offset: page * PAGE_SIZE,
              q: query || undefined,
              collector: collectorFilter || undefined,
              os_family: osFilter || undefined,
            },
          },
        }),
        api.GET("/api/v1/sites", { params: { query: { limit: 200 } } }),
      ]);
      if (devices.error) throw new Error(errorMessage(devices.error));
      if (sites.error) throw new Error(errorMessage(sites.error));
      return {
        devices: devices.data.items,
        total: devices.data.total,
        sites: Object.fromEntries(
          sites.data.items.map((site) => [site.id, site]),
        ) as Record<string, SiteV1>,
      };
    },
    placeholderData: (previous) => previous,
  });

  const statusQuery = useQuery({
    queryKey: ["v1-device-status"],
    queryFn: async () => {
      const response = await api.GET("/api/v1/devices/status");
      if (response.error) throw new Error(errorMessage(response.error));
      return Object.fromEntries(
        response.data.map((item) => [item.device_id, item]),
      ) as Record<string, DeviceV1Status>;
    },
    refetchInterval: 10_000,
  });

  const devices = useMemo(() => devicesQuery.data?.devices ?? [], [devicesQuery.data]);
  const total = devicesQuery.data?.total ?? 0;
  const sites = devicesQuery.data?.sites ?? {};
  const statusMap = useMemo(() => statusQuery.data ?? {}, [statusQuery.data]);

  const filtered = useMemo(() => {
    if (statusFilter === "all") return devices;
    return devices.filter((d) => {
      const s = statusMap[d.id];
      const up = s?.up;
      return statusFilter === "up" ? up === true : up === false;
    });
  }, [devices, statusMap, statusFilter]);

  const downDevices = filtered.filter((d) => statusMap[d.id]?.up === false);
  const upDevices = filtered.filter((d) => statusMap[d.id]?.up !== false);

  const selected = devices.find((d) => d.id === selectedId) ?? null;

  const upCount = Object.values(statusMap).filter((s) => s.up === true).length;
  const downCount = Object.values(statusMap).filter((s) => s.up === false).length;
  const avgLatency =
    Object.values(statusMap)
      .filter((s) => s.up === true && s.latency_ms != null)
      .reduce((acc, s, _, arr) => acc + (s.latency_ms ?? 0) / arr.length, 0) || null;

  const removeDevice = async (device: DeviceV1) => {
    try {
      const response = await api.DELETE("/api/v1/devices/{device_id}", {
        params: { path: { device_id: device.id } },
      });
      if (response.error) throw new Error(errorMessage(response.error));
      setConfirmDelete(null);
      setSelectedId(null);
      setPage(0);
      onDeleted();
    } catch (reason: unknown) {
      window.alert(errorMessage(reason));
    }
  };

  const renderRow = (device: DeviceV1) => {
    const status = statusMap[device.id];
    const state =
      status?.up == null ? "unknown" : status.up ? "online" : "offline";
    const isSelected = selectedId === device.id;
    return (
      <tr
        key={device.id}
        tabIndex={0}
        className={isSelected ? "selected-row" : ""}
        onClick={() => setSelectedId(device.id)}
        onKeyDown={(e) => {
          if (e.key === "Enter") setSelectedId(device.id);
        }}
        aria-selected={isSelected}
      >
        <td>
          <span className={`status status-${state}`}>
            <span className="status-dot" aria-hidden="true" />
            <span className="sr-only">{state === "online" ? "Up" : "Down"}</span>
          </span>
        </td>
        <td>
          <span className="device-name">{device.name}</span>
          <span className="device-host">
            {formatCollector(device.collector)} · {formatOsFamily(device.os_family)} ·{" "}
            {sites[device.site_id]?.name ?? device.site_id}
          </span>
        </td>
        <td className="mono">{device.ip_address}</td>
        <td className="mono">{formatLatency(status?.latency_ms)}</td>
        <td className="mono">
          {showsPacketLoss(device.check_type) && status?.packet_loss_percent != null
            ? `${status.packet_loss_percent.toFixed(1)}%`
            : "—"}
        </td>
      </tr>
    );
  };

  const renderGroup = (title: string, items: DeviceV1[]) => {
    if (items.length === 0) return null;
    return (
      <>
        <tr className="group-header">
          <td colSpan={5}>
            <strong>{title}</strong>
          </td>
        </tr>
        {items.map(renderRow)}
      </>
    );
  };

  return (
    <section className="page-section" aria-labelledby="devices-title">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            INVENTORY <span> / </span> DEVICES
          </p>
          <h1 id="devices-title">Device inventory</h1>
          <p className="subtitle">
            Stable device identities with live ICMP reachability.
          </p>
        </div>
        {canManage && (
          <button className="button button-primary" onClick={onAdd}>
            + Add device
          </button>
        )}
      </div>

      {devicesQuery.error && (
        <p className="banner banner-error">{errorMessage(devicesQuery.error)}</p>
      )}

      <div className="summary-tiles">
        <div className="summary-tile">
          <span className="summary-label">Devices</span>
          <span className="summary-value">{total}</span>
        </div>
        <div className="summary-tile">
          <span className="summary-label">Up</span>
          <span className="summary-value">{upCount}</span>
        </div>
        <div className="summary-tile">
          <span className="summary-label">Down</span>
          <span className="summary-value">{downCount}</span>
        </div>
        <div className="summary-tile">
          <span className="summary-label">Avg latency (up)</span>
          <span className="summary-value">
            {avgLatency == null ? "—" : `${avgLatency.toFixed(1)} ms`}
          </span>
        </div>
      </div>

      <div className="inventory-filters">
        <label>
          Search
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Name, IP, vendor or model"
          />
        </label>
        <div className="status-buttons">
          {(["all", "down", "up"] as const).map((s) => {
            const count =
              s === "all"
                ? devices.length
                : s === "down"
                  ? downCount
                  : upCount;
            return (
              <button
                key={s}
                className={`button ${statusFilter === s ? "button-primary" : ""}`}
                onClick={() => {
                  setStatusFilter(s);
                  setPage(0);
                }}
              >
                {s === "all" ? "All" : s === "down" ? "Down" : "Up"} · {count}
              </button>
            );
          })}
        </div>
        <label>
          Collector
          <select
            value={collectorFilter}
            onChange={(e) => {
              setCollectorFilter(e.target.value as CollectorV1 | "");
              setPage(0);
            }}
          >
            <option value="">All collectors</option>
            <option value="generic_snmp">Generic SNMP</option>
            <option value="mikrotik">MikroTik</option>
            <option value="cisco">Cisco</option>
          </select>
        </label>
        <label>
          OS family
          <select
            value={osFilter}
            onChange={(e) => {
              setOsFilter(e.target.value as OsFamily | "");
              setPage(0);
            }}
          >
            <option value="">All OS families</option>
            {OS_FAMILIES.map((family) => (
              <option value={family} key={family}>
                {formatOsFamily(family)}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="inventory-layout">
        <div className="inventory-list">
          {devicesQuery.isPending ? (
            <p className="muted">Loading devices…</p>
          ) : filtered.length === 0 ? (
            <p className="muted">No devices match the current filters.</p>
          ) : (
            <>
              <div className="table-wrap">
                <table className="device-table">
                  <thead>
                    <tr>
                      <th aria-label="Status" />
                      <th>Device</th>
                      <th>IP address</th>
                      <th>Latency</th>
                      <th>Packet loss</th>
                    </tr>
                  </thead>
                  <tbody>
                    {renderGroup("Needs attention", downDevices)}
                    {renderGroup("Up", upDevices)}
                  </tbody>
                </table>
              </div>
              <div className="pagination">
                <span className="muted">
                  {total === 0 ? 0 : page * PAGE_SIZE + 1}–
                  {Math.min((page + 1) * PAGE_SIZE, total)} of {total}
                  {devicesQuery.isFetching ? " · updating" : ""}
                </span>
                <div className="pagination-actions">
                  <button
                    className="button"
                    disabled={page === 0}
                    onClick={() => setPage((c) => Math.max(0, c - 1))}
                  >
                    Previous
                  </button>
                  <button
                    className="button"
                    disabled={page * PAGE_SIZE + PAGE_SIZE >= total}
                    onClick={() => setPage((c) => c + 1)}
                  >
                    Next
                  </button>
                </div>
              </div>
            </>
          )}
        </div>

        <aside className="detail-panel">
          {selected ? (
            <>
              <h2>{selected.name}</h2>
              <p className="mono">{selected.ip_address}</p>
              <dl className="detail-list">
                <div>
                  <dt>Status</dt>
                  <dd>
                    {statusMap[selected.id]?.up === true
                      ? "Up"
                      : statusMap[selected.id]?.up === false
                        ? "Down"
                        : "No data"}
                  </dd>
                </div>
                <div>
                  <dt>Site</dt>
                  <dd>{sites[selected.site_id]?.name ?? selected.site_id}</dd>
                </div>
                <div>
                  <dt>Platform</dt>
                  <dd>{formatOsFamily(selected.os_family)}</dd>
                </div>
                <div>
                  <dt>Collector</dt>
                  <dd>{formatCollector(selected.collector)}</dd>
                </div>
                <div>
                  <dt>Profile</dt>
                  <dd>{selected.profile ?? "None"}</dd>
                </div>
                <div>
                  <dt>Packet loss</dt>
                  <dd>
                    {statusMap[selected.id]?.packet_loss_percent != null
                      ? `${statusMap[selected.id]!.packet_loss_percent!.toFixed(1)}%`
                      : "—"}
                  </dd>
                </div>
              </dl>
              <div className="row-actions" style={{ marginTop: 16 }}>
                <button className="button button-primary" onClick={() => onOpen(selected.id)}>
                  Open
                </button>
                {canManage && (
                  <button className="button" onClick={() => onEdit(selected.id)}>
                    Edit
                  </button>
                )}
                {canManage && (
                  <button
                    className="button link-danger"
                    onClick={() => setConfirmDelete(selected)}
                  >
                    Delete
                  </button>
                )}
              </div>
            </>
          ) : (
            <p className="muted">Select a device to see details.</p>
          )}
        </aside>
      </div>

      {confirmDelete && (
        <div className="dialog-backdrop">
          <div className="device-dialog">
            <h2>Delete {confirmDelete.name}?</h2>
            <p>This cannot be undone.</p>
            <div className="row-actions">
              <button className="button" onClick={() => setConfirmDelete(null)}>
                Cancel
              </button>
              <button
                className="button button-primary"
                onClick={() => void removeDevice(confirmDelete)}
              >
                Delete
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

export default DeviceInventoryV1;
