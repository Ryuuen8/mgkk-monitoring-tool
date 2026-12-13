import { useEffect, useMemo, useRef, useState } from "react";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import * as echarts from "echarts/core";
import { BarChart, PieChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts";
import {
  api,
  errorMessage,
  fetchDeviceMetric,
  formatTimestamp,
  type AlertEvent,
  type DeviceV1,
  type DeviceV1Status,
} from "../api/client";
import { useLiveEvents } from "../hooks/useLiveEvents";
import { mergeTheme } from "../metrics/echartsTheme";
import { METRICS, RANGE_OPTIONS } from "../metrics/registry";
import { MetricGraphTile } from "./MetricGraphTile";

echarts.use([
  BarChart,
  PieChart,
  GridComponent,
  LegendComponent,
  TooltipComponent,
  CanvasRenderer,
]);

type ApiStatus = "checking" | "online" | "offline";

type Props = {
  apiStatus: ApiStatus;
  onOpenDevice: (id: string) => void;
  onDevices: () => void;
  onAlerts: () => void;
};

type DevicesPage = {
  items: DeviceV1[];
  total: number;
};

function statusLabel(up: boolean | null | undefined): string {
  if (up === true) return "Up";
  if (up === false) return "Down";
  return "No data";
}

function latencyColor(value: number): string {
  if (value >= 100) return "#ff7b72";
  if (value >= 50) return "#f2d98a";
  return "#4ae3a2";
}

function severityClass(severity: string): string {
  return severity === "critical" || severity === "warning"
    ? `severity-${severity}`
    : "severity-info";
}

function DashboardChart({
  option,
  ariaLabel,
  height = 220,
}: {
  option: EChartsCoreOption;
  ariaLabel: string;
  height?: number;
}) {
  const element = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!element.current) return;
    const chart = echarts.init(element.current);
    chart.setOption(option);
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [option]);

  return (
    <div
      ref={element}
      className="dashboard-chart"
      role="img"
      aria-label={ariaLabel}
      style={{ height }}
    />
  );
}

function OverviewDashboard({
  apiStatus,
  onOpenDevice,
  onDevices,
  onAlerts,
}: Props) {
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const [selectedId, setSelectedId] = useState("");
  const rangeHours = Number(searchParams.get("range") || "24");
  const activeRange =
    RANGE_OPTIONS.find((option) => option.hours === rangeHours) ??
    RANGE_OPTIONS[1];

  const devicesQuery = useQuery<DevicesPage>({
    queryKey: ["v1-devices", "dashboard"],
    queryFn: async () => {
      const response = await api.GET("/api/v1/devices", {
        params: { query: { limit: 200, active: true } },
      });
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 60_000,
  });

  const statusQuery = useQuery<Record<string, DeviceV1Status>>({
    queryKey: ["v1-device-status"],
    queryFn: async () => {
      const response = await api.GET("/api/v1/devices/status");
      if (response.error) throw new Error(errorMessage(response.error));
      return Object.fromEntries(
        response.data.map((item) => [item.device_id, item]),
      );
    },
    refetchInterval: 15_000,
  });

  const alertsQuery = useQuery<AlertEvent[]>({
    queryKey: ["dashboard-alerts"],
    queryFn: async () => {
      const response = await api.GET("/api/v1/alerts", {
        params: { query: { status: "firing", limit: 100 } },
      });
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data.items;
    },
    refetchInterval: 20_000,
  });

  useLiveEvents((event) => {
    if (event.type === "device_status" && event.device_id) {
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
            last_seen_at:
              event.timestamp ?? previous?.[deviceId]?.last_seen_at ?? null,
          },
        }),
      );
    }
    if (event.type === "alert_fired" || event.type === "alert_resolved") {
      void queryClient.invalidateQueries({ queryKey: ["dashboard-alerts"] });
    }
  });

  const devices = useMemo(
    () => devicesQuery.data?.items ?? [],
    [devicesQuery.data],
  );
  const alerts = useMemo(() => alertsQuery.data ?? [], [alertsQuery.data]);
  const devicesPending = devicesQuery.isPending;
  const statusPending = statusQuery.isPending;
  const alertsPending = alertsQuery.isPending;

  const statusById = useMemo(
    () => new Map(Object.entries(statusQuery.data ?? {})),
    [statusQuery.data],
  );
  const statuses = useMemo(
    () =>
      [...statusById.values()].sort((a, b) => a.name.localeCompare(b.name)),
    [statusById],
  );
  const deviceById = useMemo(
    () => new Map(devices.map((device) => [device.id, device])),
    [devices],
  );

  const upCount = statuses.filter((item) => item.up === true).length;
  const downCount = statuses.filter((item) => item.up === false).length;
  const unknownCount = statuses.length - upCount - downCount;
  const totalDevices = Math.max(devicesQuery.data?.total ?? 0, devices.length);
  const avgLatency = useMemo(() => {
    const values = statuses
      .filter((item) => item.up === true && item.latency_ms != null)
      .map((item) => item.latency_ms as number);
    if (values.length === 0) return null;
    return values.reduce((total, value) => total + value, 0) / values.length;
  }, [statuses]);

  const attentionAll = useMemo(
    () =>
      statuses
        .filter((item) => item.up !== true)
        .sort((a, b) => {
          if (a.up === false && b.up !== false) return -1;
          if (b.up === false && a.up !== false) return 1;
          return a.name.localeCompare(b.name);
        }),
    [statuses],
  );
  const attention = attentionAll.slice(0, 6);
  const visibleAlerts = alerts.slice(0, 5);

  const preferredDevice =
    devices.find((device) => statusById.get(device.id)?.up === true) ??
    devices[0];
  const effectiveSelectedId = devices.some((device) => device.id === selectedId)
    ? selectedId
    : (preferredDevice?.id ?? "");
  const selectedDevice = deviceById.get(effectiveSelectedId);
  const selectedStatus = statusById.get(effectiveSelectedId);

  const metricQueries = useQueries({
    queries: METRICS.map((metric) => ({
      queryKey: ["v1-device-metric", effectiveSelectedId, metric.key, activeRange.hours],
      queryFn: () =>
        fetchDeviceMetric(effectiveSelectedId, metric.key, activeRange.hours),
      enabled: Boolean(effectiveSelectedId),
      refetchInterval: 30_000,
    })),
  });

  const statusChartOption = useMemo(
    () =>
      mergeTheme(
        {
          tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)" },
          legend: { top: 0 },
          series: [
            {
              type: "pie",
              radius: ["58%", "80%"],
              center: ["50%", "56%"],
              itemStyle: { borderColor: "#141d1a", borderWidth: 2 },
              label: { show: false },
              data: [
                {
                  name: "Up",
                  value: upCount,
                  itemStyle: { color: "#4ae3a2" },
                },
                {
                  name: "Down",
                  value: downCount,
                  itemStyle: { color: "#ff7b72" },
                },
                {
                  name: "No data",
                  value: unknownCount,
                  itemStyle: { color: "#84919c" },
                },
              ].filter((item) => item.value > 0),
            },
          ],
        },
        { cartesian: false },
      ),
    [upCount, downCount, unknownCount],
  );

  const latencyItems = useMemo(
    () =>
      statuses
        .filter((item) => item.latency_ms != null)
        .sort((a, b) => (b.latency_ms ?? 0) - (a.latency_ms ?? 0))
        .slice(0, 10)
        .reverse(),
    [statuses],
  );

  const latencyChartOption = useMemo(
    () =>
      mergeTheme({
        grid: { left: 8, right: 20, top: 8, bottom: 8, containLabel: true },
        tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
        xAxis: { type: "value", name: "ms", nameGap: 6 },
        yAxis: {
          type: "category",
          data: latencyItems.map((item) => item.name),
          axisLabel: {
            color: "#9aa7b2",
            fontSize: 10,
            formatter: (value: string) =>
              value.length > 18 ? `${value.slice(0, 17)}…` : value,
          },
          axisLine: { show: false },
          axisTick: { show: false },
        },
        series: [
          {
            type: "bar",
            barWidth: 9,
            itemStyle: { borderRadius: [0, 4, 4, 0] },
            data: latencyItems.map((item) => ({
              value: item.latency_ms,
              itemStyle: { color: latencyColor(item.latency_ms ?? 0) },
            })),
          },
        ],
      }),
    [latencyItems],
  );

  const refreshError = devicesQuery.error ?? alertsQuery.error;
  const apiLabel = {
    checking: "Checking",
    online: "Operational",
    offline: "Unavailable",
  }[apiStatus];

  return (
    <section className="page-section dashboard-overview">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            OPERATIONS CENTER <span> / </span> OVERVIEW
          </p>
          <h1>Network operations at a glance.</h1>
          <p className="subtitle">
            Live device health, current latency, active alerts, and per-device
            telemetry.
          </p>
        </div>
        <div className="heading-actions">
          <button className="button" onClick={onAlerts} type="button">
            View alerts
          </button>
          <button className="button button-primary" onClick={onDevices} type="button">
            View devices
          </button>
        </div>
      </div>

      {refreshError && (
        <p className="banner banner-error">
          Dashboard data is partially unavailable: {errorMessage(refreshError)}
        </p>
      )}
      {statusQuery.error && (
        <p className="banner banner-warning">
          Live status and telemetry need Prometheus. Inventory and alert history
          are still available, but up/down counts, latency, and device graphs
          may be unavailable.
        </p>
      )}

      <div className="dashboard-kpis">
        <div className="dashboard-kpi">
          <span className="dashboard-kpi-label">Devices</span>
          <strong className="dashboard-kpi-value">
            {devicesPending ? "—" : totalDevices}
          </strong>
          <span className="dashboard-kpi-hint">
            {devicesPending
              ? "Loading inventory…"
              : avgLatency == null
                ? "No latency samples"
                : `Avg latency ${avgLatency.toFixed(1)} ms`}
          </span>
        </div>
        <div className="dashboard-kpi">
          <span className="dashboard-kpi-label">Up</span>
          <strong className="dashboard-kpi-value dashboard-up">
            {statusQuery.error || statusPending ? "—" : upCount}
          </strong>
          <span className="dashboard-kpi-hint">
            {statusPending
              ? "Loading status…"
              : statuses.length > 0
                ? `${Math.round((upCount / statuses.length) * 100)}% of active devices`
                : "Waiting for samples"}
          </span>
        </div>
        <div className="dashboard-kpi">
          <span className="dashboard-kpi-label">Down</span>
          <strong className="dashboard-kpi-value dashboard-down">
            {statusQuery.error || statusPending ? "—" : downCount}
          </strong>
          <span className="dashboard-kpi-hint">
            {statusPending
              ? "Loading status…"
              : downCount > 0
                ? "Needs attention"
                : "Nothing down"}
          </span>
        </div>
        <div className="dashboard-kpi">
          <span className="dashboard-kpi-label">No data</span>
          <strong className="dashboard-kpi-value">
            {statusQuery.error || statusPending ? "—" : unknownCount}
          </strong>
          <span className="dashboard-kpi-hint">
            {statusPending ? "Loading status…" : "Awaiting first poll"}
          </span>
        </div>
        <div className="dashboard-kpi">
          <span className="dashboard-kpi-label">Active alerts</span>
          <strong className="dashboard-kpi-value">
            {alertsQuery.error || alertsPending ? "—" : alerts.length}
          </strong>
          <span className="dashboard-kpi-hint">
            {alertsPending
              ? "Loading alerts…"
              : alerts.length > 0
                ? "Firing now"
                : "All clear"}
          </span>
        </div>
      </div>

      <div className="dashboard-grid dashboard-grid-charts">
        <article className="dashboard-panel">
          <div className="section-heading">
            <h2>Fleet status</h2>
            <span className="service-count">
              {statuses.length.toString().padStart(2, "0")} ACTIVE
            </span>
          </div>
          {statusPending ? (
            <p className="empty-state">Loading device status…</p>
          ) : statuses.length > 0 ? (
            <DashboardChart
              option={statusChartOption}
              ariaLabel={`Fleet status: ${upCount} up, ${downCount} down, ${unknownCount} without data`}
            />
          ) : (
            <p className="empty-state">
              {statusQuery.error
                ? "Status is unavailable while Prometheus is offline."
                : "No active devices report status yet."}
            </p>
          )}
        </article>

        <article className="dashboard-panel">
          <div className="section-heading">
            <h2>Current latency</h2>
            <span className="service-count">TOP 10</span>
          </div>
          {statusPending ? (
            <p className="empty-state">Loading latency samples…</p>
          ) : latencyItems.length > 0 ? (
            <DashboardChart
              option={latencyChartOption}
              ariaLabel="Current latency by device"
            />
          ) : (
            <p className="empty-state">No latency samples in the last poll.</p>
          )}
        </article>

        <article className="dashboard-panel">
          <div className="section-heading">
            <h2>Active alerts</h2>
            <button className="link-button" onClick={onAlerts} type="button">
              View all
            </button>
          </div>
          {alertsPending ? (
            <p className="empty-state">Loading alerts…</p>
          ) : alertsQuery.error ? (
            <p className="muted">Alerts unavailable.</p>
          ) : alerts.length === 0 ? (
            <div className="empty-state dashboard-empty">
              <h3>No active alerts</h3>
              <p>Prometheus has not fired anything since the last check.</p>
            </div>
          ) : (
            <ul className="dashboard-alert-list">
              {visibleAlerts.map((alert) => {
                const alertDeviceId = alert.labels.device_id;
                return (
                  <li key={alert.id}>
                    <button
                      className="dashboard-alert-item"
                      onClick={() => {
                        if (typeof alertDeviceId === "string") {
                          onOpenDevice(alertDeviceId);
                        } else {
                          onAlerts();
                        }
                      }}
                      type="button"
                    >
                      <span className={`severity ${severityClass(alert.severity)}`}>
                        {alert.severity}
                      </span>
                      <span className="dashboard-alert-name">
                        {alert.alertname}
                        <span className="device-host">
                          {[alert.device_name, alert.site]
                            .filter(Boolean)
                            .join(" · ") || "Unassigned"}
                        </span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </article>
      </div>

      <article className="dashboard-panel dashboard-device-graphs">
        <div className="dashboard-graph-heading">
          <div>
            <p className="eyebrow">DEVICE TELEMETRY</p>
            <h2>Device graphs</h2>
            {selectedDevice ? (
              <p className="muted">
                {selectedDevice.ip_address} · {statusLabel(selectedStatus?.up)} ·{" "}
                {selectedDevice.collector.replace("_", " ")}
              </p>
            ) : (
              <p className="muted">
                Add a device to start collecting telemetry.
              </p>
            )}
          </div>
          <div className="dashboard-controls">
            <label className="dashboard-select">
              <span>Device</span>
              <select
                value={effectiveSelectedId}
                onChange={(event) => setSelectedId(event.target.value)}
                disabled={devices.length === 0}
              >
                {devices.length === 0 && <option value="">No devices</option>}
                {devices.map((device) => (
                  <option value={device.id} key={device.id}>
                    {device.name} — {statusLabel(statusById.get(device.id)?.up)}
                  </option>
                ))}
              </select>
            </label>
            <label className="dashboard-select">
              <span>Range</span>
              <select
                value={activeRange.hours}
                onChange={(event) =>
                  setSearchParams({ range: event.target.value })
                }
              >
                {RANGE_OPTIONS.map((option) => (
                  <option value={option.hours} key={option.hours}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            {selectedDevice && (
              <button
                className="button"
                onClick={() => onOpenDevice(selectedDevice.id)}
                type="button"
              >
                Open device
              </button>
            )}
          </div>
        </div>

        {selectedDevice ? (
          <div className="metric-tiles-grid">
            {METRICS.map((metric, index) => {
              const query = metricQueries[index];
              return (
                <MetricGraphTile
                  key={metric.key}
                  metric={metric}
                  data={query.data ?? null}
                  isLoading={query.isPending}
                  error={(query.error as Error | null) ?? null}
                  rangeLabel={activeRange.label}
                />
              );
            })}
          </div>
        ) : (
          <div className="empty-state">
            <h3>No device graphs yet</h3>
            <p>Add a device to see latency, availability, bandwidth, and resources.</p>
          </div>
        )}
      </article>

      <div className="dashboard-grid dashboard-grid-bottom">
        <article className="dashboard-panel">
          <div className="section-heading">
            <h2>Needs attention</h2>
            <span className="service-count">
              {attentionAll.length.toString().padStart(2, "0")} DEVICES
            </span>
          </div>
          {statusPending ? (
            <p className="empty-state">Loading device status…</p>
          ) : attention.length === 0 ? (
            <p className="empty-state">Every monitored device is up.</p>
          ) : (
            <ul className="dashboard-device-list">
              {attention.map((item) => {
                const device = deviceById.get(item.device_id);
                return (
                  <li key={item.device_id}>
                    <button
                      className="dashboard-device-item"
                      onClick={() => onOpenDevice(item.device_id)}
                      type="button"
                    >
                      <span
                        className={`status status-${
                          item.up === false ? "offline" : "unknown"
                        }`}
                      >
                        <span className="status-dot" />
                        {statusLabel(item.up)}
                      </span>
                      <span className="dashboard-device-name">
                        {item.name}
                        <span className="device-host">
                          {device?.ip_address ?? "—"} · Last seen{" "}
                          {formatTimestamp(item.last_seen_at)}
                        </span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </article>

        <article className="dashboard-panel">
          <div className="section-heading">
            <h2>Platform</h2>
            <span className="service-count">SERVICES</span>
          </div>
          <div className="dashboard-service-list">
            <div className="dashboard-service-row">
              <span>Monitoring API</span>
              <span className={`status status-${apiStatus}`}>
                <span className="status-dot" />
                {apiLabel}
              </span>
            </div>
            <div className="dashboard-service-row">
              <span>Live metrics</span>
              <span
                className={`status status-${
                  statusPending
                    ? "checking"
                    : statusQuery.error
                      ? "offline"
                      : "online"
                }`}
              >
                <span className="status-dot" />
                {statusPending
                  ? "Checking"
                  : statusQuery.error
                    ? "Unavailable"
                    : "Online"}
              </span>
            </div>
            <div className="dashboard-service-row">
              <span>Active devices</span>
              <span className="mono">{statuses.length}</span>
            </div>
            <div className="dashboard-service-row">
              <span>Last refreshed</span>
              <span className="mono">
                {statusQuery.dataUpdatedAt
                  ? new Date(statusQuery.dataUpdatedAt).toLocaleTimeString()
                  : "—"}
              </span>
            </div>
          </div>
          <p className="muted dashboard-service-note">
            The poller checks each active device independently. A healthy API
            does not guarantee every device is reachable.
          </p>
          <button className="button" onClick={onDevices} type="button">
            Open device inventory
          </button>
        </article>
      </div>
    </section>
  );
}

export default OverviewDashboard;
