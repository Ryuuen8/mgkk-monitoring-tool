import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useQuery, useQueries, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { ErrorBoundary } from "./ErrorBoundary";
import {
  api,
  autoBandwidthInterface,
  errorMessage,
  fetchDeviceMetric,
  formatLatency,
  formatMbps,
  formatOsFamily,
  formatPercent,
  peakUtilization,
  showsPacketLoss,
  type DeviceBandwidth,
  type DeviceHostMetrics,
  type DeviceMetricSeries,
  type DeviceV1,
  type DeviceV1Status,
  type InterfaceAttachment,
  type InterfaceConnectivity,
  type InterfaceMetrics,
  type NetworkInterface,
} from "../api/client";
import { useLiveEvents } from "../hooks/useLiveEvents";
import { METRICS, RANGE_OPTIONS as REGISTRY_RANGE_OPTIONS, type MetricEntry, type RangeOption } from "../metrics/registry";
import { MetricGraphTile } from "./MetricGraphTile";
import { RangeSelector } from "./RangeSelector";
import { DeviceFactsPanel } from "./DeviceFactsPanel";
import { HostSensorsPanel } from "./HostSensorsPanel";
import { NotCollectedList } from "./NotCollectedList";

type Props = {
  deviceId: string;
  canManage: boolean;
  onBack: () => void;
  onEdit: (id: string) => void;
  onCoverage: () => void;
};

echarts.use([
  BarChart,
  LineChart,
  GridComponent,
  LegendComponent,
  TooltipComponent,
  CanvasRenderer,
]);

const BANDWIDTH_RANGE_OPTIONS = [
  { hours: 24, label: "24 hours", step: 300 },
  { hours: 168, label: "7 days", step: 1800 },
  { hours: 720, label: "30 days", step: 3600 },
] as const;

/** Host board temperature history read from LibreHardwareMonitor. */
const HOST_CPU_TEMPERATURE_METRIC: MetricEntry = {
  key: "host_cpu_temperature",
  label: "Host CPU temperature",
  unit: "°C",
  chartType: "line",
  span2: false,
  color: "#e7aa64",
  format: (value) => (value == null ? "—" : value.toFixed(1)),
  yAxisMin: 0,
  accessibleSummary: (current, points) => {
    const valid = points.filter((point) => point.value != null);
    if (current == null && valid.length === 0) {
      return "Host CPU temperature: no data";
    }
    const peak =
      valid.length > 0
        ? Math.max(...valid.map((point) => point.value ?? 0))
        : null;
    return `Host CPU temperature: ${current == null ? "—" : `${current.toFixed(1)} °C`}, peak ${peak == null ? "—" : `${peak.toFixed(1)} °C`} over range`;
  },
};

const GRAPH_REFETCH_INTERVAL_MS = 30_000;
// Prometheus scrapes worker gauges every 15 seconds.
const PROMETHEUS_SCRAPE_GRACE_MS = 16_000;
const DEVICE_HEALTH_EVENT_FIELDS = [
  "cpu_usage_percent",
  "memory_used_bytes",
  "memory_total_bytes",
  "disk_used_bytes",
  "disk_total_bytes",
  "temperature_celsius",
  "voltage_volts",
  "fan_speed_rpm",
  "fans_ok",
  "power_supplies_ok",
  "power_supplies_total",
  "power_supplies_failed",
  "uptime_seconds",
] as const;

function statusLabel(value: number | null): string {
  if (value === 1) return "Up";
  if (value === 2) return "Down";
  return value == null ? "Unknown" : `Status ${value}`;
}

function formatSpeed(value: number | null): string {
  if (value == null) return "—";
  if (value >= 1_000_000_000) {
    return `${(value / 1_000_000_000).toFixed(2)} Gbps`;
  }
  return `${(value / 1_000_000).toFixed(0)} Mbps`;
}

function formatMemory(used: number | null, total: number | null): string {
  if (used == null || total == null || total <= 0) return "—";
  return `${((used / total) * 100).toFixed(0)}%`;
}

/** Values shown in the device resource-utilization chart. */
function utilizationRows(
  device: Pick<
    DeviceV1,
    "cpu_usage_percent" | "memory_used_bytes" | "memory_total_bytes"
  >,
  peakInterfaceUtilization: number | null,
): [string, number][] {
  const rows: [string, number][] = [];
  if (
    device.cpu_usage_percent != null &&
    Number.isFinite(device.cpu_usage_percent)
  ) {
    rows.push(["CPU", device.cpu_usage_percent]);
  }
  if (
    device.memory_used_bytes != null &&
    device.memory_total_bytes != null &&
    device.memory_total_bytes > 0
  ) {
    rows.push([
      "Memory",
      (device.memory_used_bytes / device.memory_total_bytes) * 100,
    ]);
  }
  if (
    peakInterfaceUtilization != null &&
    Number.isFinite(peakInterfaceUtilization)
  ) {
    rows.push(["Peak interface", peakInterfaceUtilization]);
  }
  return rows;
}

function interfaceLabel(item: NetworkInterface): string {
  return item.description ? `${item.name} · ${item.description}` : item.name;
}

function attachmentLabel(item: InterfaceAttachment): string {
  if (item.kind === "neighbor") {
    const name = item.remote_name ?? "neighbour";
    return item.remote_interface
      ? `${name} · ${item.remote_interface}`
      : name;
  }
  return item.mac ?? "unknown MAC";
}

function DeviceDetailV1({
  deviceId,
  canManage,
  onBack,
  onEdit,
  onCoverage,
}: Props) {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialRangeHours = Number(searchParams.get("range") || "24");
  const [rangeHours, setRangeHours] = useState<number>(initialRangeHours);
  const [reachabilityRangeMinutes, setReachabilityRangeMinutes] = useState(1440);
  const [selectedInterfaceId, setSelectedInterfaceId] = useState<number | null>(null);
  const [showInterfaces, setShowInterfaces] = useState(false);
  const [editingInterfaceId, setEditingInterfaceId] = useState<number | null>(null);
  const [speedOverride, setSpeedOverride] = useState("");
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savingSpeed, setSavingSpeed] = useState(false);
  const bandwidthChartElement = useRef<HTMLDivElement>(null);
  const utilizationChartElement = useRef<HTMLDivElement>(null);
  const trafficChartElement = useRef<HTMLDivElement>(null);
  const errorChartElement = useRef<HTMLDivElement>(null);
  const reachabilityChartElement = useRef<HTMLDivElement>(null);
  const graphRefreshTimer = useRef<number | null>(null);
  const queryClient = useQueryClient();

  const handleRangeChange = (range: RangeOption) => {
    setRangeHours(range.hours);
    setSearchParams({ range: String(range.hours) });
  };

  const liveConnection = useLiveEvents((event) => {
    if (event.device_id !== deviceId) return;

    if (event.type === "device_status") {
      queryClient.setQueryData<Record<string, DeviceV1Status>>(
        ["v1-device-status"],
        (previous) => {
          const existing = previous?.[deviceId];
          return {
            ...previous,
            [deviceId]: {
              device_id: deviceId,
              name: event.device ?? existing?.name ?? "",
              up: Boolean(event.up),
              latency_ms: event.latency_ms ?? null,
              packet_loss_percent: event.packet_loss_percent ?? null,
              last_seen_at: event.timestamp ?? existing?.last_seen_at ?? null,
            },
          };
        },
      );
    }
    if (event.type === "device_health") {
      queryClient.setQueryData<DeviceV1>(
        ["v1-device", deviceId],
        (previous) => {
          if (!previous) return previous;
          const updates: Record<string, number | boolean | null> = {};
          for (const field of DEVICE_HEALTH_EVENT_FIELDS) {
            const value = event[field];
            if (value !== undefined) updates[field] = value;
          }
          return { ...previous, ...updates };
        },
      );
    }
    if (
      event.type === "interface_status" &&
      event.interface
    ) {
      queryClient.setQueryData<NetworkInterface[]>(
        ["v1-device-interfaces", deviceId],
        (previous) =>
          previous?.map((item) =>
            item.name === event.interface
              ? {
                  ...item,
                  admin_status: event.admin_status ?? item.admin_status,
                  oper_status: event.oper_status ?? item.oper_status,
                }
              : item,
          ),
      );
    }
    if (event.type === "device_metrics") {
      if (graphRefreshTimer.current !== null) {
        window.clearTimeout(graphRefreshTimer.current);
      }
      graphRefreshTimer.current = window.setTimeout(() => {
        graphRefreshTimer.current = null;
        const queryKeys = [
          ["v1-device", deviceId],
          ["v1-device-metric", deviceId],
          ["v1-device-metrics", deviceId],
          ["v1-device-interfaces", deviceId],
          ["v1-interface-summary", deviceId],
          ["v1-interface-metrics", deviceId],
          ["v1-device-bandwidth", deviceId],
        ];
        for (const queryKey of queryKeys) {
          void queryClient.invalidateQueries({ queryKey });
        }
      }, PROMETHEUS_SCRAPE_GRACE_MS);
    }
  });

  useEffect(
    () => () => {
      if (graphRefreshTimer.current !== null) {
        window.clearTimeout(graphRefreshTimer.current);
      }
    },
    [],
  );

  const statusQuery = useQuery<Record<string, DeviceV1Status>>({
    queryKey: ["v1-device-status"],
    queryFn: async () => {
      const response = await api.GET("/api/v1/devices/status");
      if (response.error) throw new Error(errorMessage(response.error));
      return Object.fromEntries(
        response.data.map((item) => [item.device_id, item]),
      );
    },
    refetchInterval: 10_000,
  });

  const deviceQuery = useQuery({
    queryKey: ["v1-device", deviceId],
    queryFn: async () => {
      const response = await api.GET("/api/v1/devices/{device_id}", {
        params: { path: { device_id: deviceId } },
      });
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: GRAPH_REFETCH_INTERVAL_MS,
  });

  // LibreHardwareMonitor readings, only when this device is the Docker host.
  const hostMetricsQuery = useQuery<DeviceHostMetrics>({
    queryKey: ["v1-device-host-metrics", deviceId, rangeHours],
    queryFn: async () => {
      const response = await api.GET(
        "/api/v1/devices/{device_id}/host-metrics",
        {
          params: {
            path: { device_id: deviceId },
            query: { range_hours: rangeHours },
          },
        },
      );
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: GRAPH_REFETCH_INTERVAL_MS,
  });

  // Generic metric queries for graph tiles
  const metricQueries = useQueries({
    queries: METRICS.map((metric) => ({
      queryKey: ["v1-device-metric", deviceId, metric.key, rangeHours],
      queryFn: async () => {
        const response = await fetchDeviceMetric(deviceId, metric.key, rangeHours);
        return response;
      },
      refetchInterval: GRAPH_REFETCH_INTERVAL_MS,
      enabled: !!deviceId,
    })),
  });

  const metricsQuery = useQuery({
    queryKey: ["v1-device-metrics", deviceId, reachabilityRangeMinutes],
    queryFn: async () => {
      const response = await api.GET("/api/v1/devices/{device_id}/metrics", {
        params: {
          path: { device_id: deviceId },
          query: { range_minutes: reachabilityRangeMinutes, step_seconds: 30 },
        },
      });
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 30_000,
  });
  const interfacesQuery = useQuery({
    queryKey: ["v1-device-interfaces", deviceId],
    queryFn: async () => {
      const response = await api.GET("/api/v1/devices/{device_id}/interfaces", {
        params: { path: { device_id: deviceId } },
      });
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 30_000,
  });

  const interfaces = interfacesQuery.data ?? [];
  const connectivityQuery = useQuery<InterfaceConnectivity[]>({
    queryKey: ["v1-device-connectivity", deviceId],
    enabled: interfaces.length > 0,
    queryFn: async () => {
      const response = await api.GET(
        "/api/v1/devices/{device_id}/connectivity",
        { params: { path: { device_id: deviceId } } },
      );
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 60_000,
  });
  const connectivityById = new Map(
    (connectivityQuery.data ?? []).map((item) => [item.interface_id, item]),
  );
  const range = BANDWIDTH_RANGE_OPTIONS.find((option) => option.hours === rangeHours)!;
  const summaryQuery = useQuery({
    queryKey: ["v1-interface-summary", deviceId],
    enabled: interfaces.length > 0,
    queryFn: async () => {
      const response = await api.GET(
        "/api/v1/devices/{device_id}/interfaces/summary",
        { params: { path: { device_id: deviceId } } },
      );
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 30_000,
  });
  const summaryById = new Map(
    (summaryQuery.data ?? []).map((item) => [item.interface_id, item]),
  );
  const interfaceTraffic = new Map(
    (summaryQuery.data ?? []).map((item) => [
      item.interface_id,
      (item.current_in_bits_per_second ?? 0) +
        (item.current_out_bits_per_second ?? 0),
    ]),
  );
  const effectiveInterfaceId =
    interfaces.some((item) => item.id === selectedInterfaceId)
      ? selectedInterfaceId
      : (autoBandwidthInterface(interfaces, interfaceTraffic)?.id ?? null);
  const selectedInterface = interfaces.find(
    (item) => item.id === effectiveInterfaceId,
  );
  const selectedSummary =
    effectiveInterfaceId == null
      ? undefined
      : summaryById.get(effectiveInterfaceId);
  const linkMetricsQuery = useQuery<InterfaceMetrics>({
    queryKey: [
      "v1-interface-metrics",
      deviceId,
      effectiveInterfaceId,
      rangeHours,
    ],
    enabled: effectiveInterfaceId != null,
    queryFn: async () => {
      const response = await api.GET(
        "/api/v1/devices/{device_id}/interfaces/{interface_id}/metrics",
        {
          params: {
            path: {
              device_id: deviceId,
              interface_id: effectiveInterfaceId!,
            },
            query: { range_hours: range.hours, step_seconds: range.step },
          },
        },
      );
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: GRAPH_REFETCH_INTERVAL_MS,
  });
  const selectedMetrics = linkMetricsQuery.data;
  const bandwidthQuery = useQuery<DeviceBandwidth>({
    queryKey: ["v1-device-bandwidth", deviceId, rangeHours],
    queryFn: async () => {
      const response = await api.GET("/api/v1/devices/{device_id}/bandwidth", {
        params: {
          path: { device_id: deviceId },
          query: { range_hours: range.hours, step_seconds: range.step },
        },
      });
      if (response.error) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: GRAPH_REFETCH_INTERVAL_MS,
  });
  const showLoss = showsPacketLoss(deviceQuery.data?.check_type);

  useEffect(() => {
    const element = reachabilityChartElement.current;
    const metrics: DeviceMetricSeries | undefined = metricsQuery.data;
    if (!element || !metrics) return;
    const chart = echarts.init(element);
    chart.setOption({
      backgroundColor: "transparent",
      color: ["#68d2ad", "#e7aa64"],
      animation: false,
      grid: { left: 64, right: 64, top: 42, bottom: 36 },
      legend: { top: 4, textStyle: { color: "#9aa7b2" } },
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      xAxis: {
        type: "time",
        axisLabel: { color: "#84919c" },
        axisLine: { lineStyle: { color: "#35414c" } },
        splitLine: { show: false },
      },
      yAxis: [
        {
          type: "value",
          name: "Latency (ms)",
          nameTextStyle: { color: "#9aa7b2" },
          axisLabel: { color: "#84919c" },
          splitLine: { lineStyle: { color: "#28323c" } },
        },
        ...(showLoss
          ? [
              {
                type: "value" as const,
                name: "Packet loss (%)",
                min: 0,
                max: 100,
                nameTextStyle: { color: "#9aa7b2" },
                axisLabel: { color: "#84919c" },
                splitLine: { show: false },
              },
            ]
          : []),
      ],
      series: [
        {
          name: "Latency",
          type: "line",
          showSymbol: false,
          smooth: false,
          yAxisIndex: 0,
          data: metrics.latency.map((point) => [point.t * 1000, point.value]),
        },
        ...(showLoss
          ? [
              {
                name: "Packet loss",
                type: "line" as const,
                showSymbol: false,
                step: "middle" as const,
                yAxisIndex: 1,
                data: metrics.packet_loss_percent.map((point) => [
                  point.t * 1000,
                  point.value,
                ]),
              },
            ]
          : []),
      ],
    });
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [metricsQuery.data, showLoss]);

  useEffect(() => {
    const element = utilizationChartElement.current;
    const deviceData = deviceQuery.data;
    if (!element || !deviceData) return;
    const rows = utilizationRows(
      deviceData,
      peakUtilization(summaryQuery.data ?? []),
    );
    if (rows.length === 0) return;
    const chart = echarts.init(element);
    chart.setOption({
      backgroundColor: "transparent",
      animation: false,
      grid: { left: 108, right: 62, top: 6, bottom: 22 },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      xAxis: {
        type: "value",
        min: 0,
        max: 100,
        axisLabel: {
          color: "#6f7d88",
          fontFamily: "DM Mono",
          fontSize: 10,
          formatter: "{value}%",
        },
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: "#26313a" } },
      },
      yAxis: {
        type: "category",
        data: rows.map(([label]) => label),
        axisLabel: { color: "#aab5bf", fontSize: 11 },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      series: [
        {
          type: "bar",
          barWidth: 14,
          showBackground: true,
          backgroundStyle: {
            color: "rgb(255 255 255 / 4%)",
            borderRadius: 999,
          },
          label: {
            show: true,
            position: "right",
            color: "#c3ccd4",
            fontFamily: "DM Mono",
            fontSize: 10,
            formatter: "{c}%",
          },
          data: rows.map(([, value]) => ({
            value: Number(value.toFixed(1)),
            itemStyle: {
              color:
                value >= 90 ? "#ff7b72" : value >= 70 ? "#f2d98a" : "#4ae3a2",
              borderRadius: 999,
            },
          })),
        },
      ],
    });
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [deviceQuery.data, summaryQuery.data]);

  useEffect(() => {
    const element = bandwidthChartElement.current;
    const bandwidth = bandwidthQuery.data;
    if (!element || !bandwidth) return;
    const chart = echarts.init(element);
    const sparse =
      Math.max(
        bandwidth.in_bits_per_second.length,
        bandwidth.out_bits_per_second.length,
        bandwidth.in_utilization_percent.length,
        bandwidth.out_utilization_percent.length,
      ) < 3;
    chart.setOption({
      backgroundColor: "transparent",
      color: ["#68d2ad", "#e7aa64", "#70a9e8", "#ce7f91"],
      animation: false,
      grid: { left: 64, right: 64, top: 42, bottom: 36 },
      legend: { top: 4, textStyle: { color: "#9aa7b2" } },
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      xAxis: {
        type: "time",
        axisLabel: { color: "#84919c" },
        axisLine: { lineStyle: { color: "#35414c" } },
        splitLine: { show: false },
      },
      yAxis: [
        {
          type: "value",
          name: "Mbps",
          nameTextStyle: { color: "#9aa7b2" },
          axisLabel: { color: "#84919c" },
          splitLine: { lineStyle: { color: "#28323c" } },
        },
        {
          type: "value",
          name: "Utilization %",
          min: 0,
          nameTextStyle: { color: "#9aa7b2" },
          axisLabel: { color: "#84919c" },
          splitLine: { show: false },
        },
      ],
      series: [
        ["Inbound", bandwidth.in_bits_per_second, 0],
        ["Outbound", bandwidth.out_bits_per_second, 0],
        ["Inbound utilization", bandwidth.in_utilization_percent, 1],
        ["Outbound utilization", bandwidth.out_utilization_percent, 1],
      ].map(([name, points, axis]) => ({
        name,
        type: "line",
        showSymbol: sparse,
        symbolSize: 4,
        smooth: false,
        yAxisIndex: axis as number,
        data: (points as DeviceBandwidth["in_bits_per_second"]).map((point) => [
          point.t * 1000,
          point.value == null ? null : axis === 0 ? point.value / 1_000_000 : point.value,
        ]),
      })),
    });
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [bandwidthQuery.data]);

  useEffect(() => {
    const element = trafficChartElement.current;
    if (!element || !selectedMetrics) return;
    const chart = echarts.init(element);
    chart.setOption({
      backgroundColor: "transparent",
      color: ["#68d2ad", "#e7aa64", "#70a9e8", "#ce7f91"],
      animation: false,
      grid: { left: 62, right: 62, top: 40, bottom: 34 },
      legend: { top: 2, textStyle: { color: "#9aa7b2" } },
      tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
      xAxis: {
        type: "time",
        axisLabel: { color: "#84919c" },
        axisLine: { lineStyle: { color: "#35414c" } },
      },
      yAxis: [
        {
          type: "value",
          name: "Mbps",
          nameTextStyle: { color: "#9aa7b2" },
          axisLabel: { color: "#84919c" },
          splitLine: { lineStyle: { color: "#28323c" } },
        },
        {
          type: "value",
          name: "Utilization %",
          min: 0,
          nameTextStyle: { color: "#9aa7b2" },
          axisLabel: { color: "#84919c" },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: "Inbound",
          type: "line",
          showSymbol: false,
          data: selectedMetrics.in_bits_per_second.map((point) => [
            point.t * 1000,
            point.value == null ? null : point.value / 1_000_000,
          ]),
        },
        {
          name: "Outbound",
          type: "line",
          showSymbol: false,
          data: selectedMetrics.out_bits_per_second.map((point) => [
            point.t * 1000,
            point.value == null ? null : point.value / 1_000_000,
          ]),
        },
        {
          name: "Inbound utilization",
          type: "line",
          showSymbol: false,
          yAxisIndex: 1,
          data: selectedMetrics.in_utilization_percent.map((point) => [
            point.t * 1000,
            point.value,
          ]),
        },
        {
          name: "Outbound utilization",
          type: "line",
          showSymbol: false,
          yAxisIndex: 1,
          data: selectedMetrics.out_utilization_percent.map((point) => [
            point.t * 1000,
            point.value,
          ]),
        },
      ],
    });
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [selectedMetrics]);

  useEffect(() => {
    const element = errorChartElement.current;
    if (!element || !selectedMetrics) return;
    const chart = echarts.init(element);
    chart.setOption({
      backgroundColor: "transparent",
      color: ["#e7aa64", "#ce7f91", "#70a9e8", "#b58be0", "#68d2ad"],
      animation: false,
      grid: { left: 62, right: 20, top: 40, bottom: 34 },
      legend: { top: 2, textStyle: { color: "#9aa7b2" } },
      tooltip: { trigger: "axis" },
      xAxis: {
        type: "time",
        axisLabel: { color: "#84919c" },
        axisLine: { lineStyle: { color: "#35414c" } },
      },
      yAxis: {
        type: "value",
        name: "Events / second",
        min: 0,
        nameTextStyle: { color: "#9aa7b2" },
        axisLabel: { color: "#84919c" },
        splitLine: { lineStyle: { color: "#28323c" } },
      },
      series: [
        ["Inbound errors", selectedMetrics.in_errors_per_second],
        ["Outbound errors", selectedMetrics.out_errors_per_second],
        ["CRC/FCS errors", selectedMetrics.crc_errors_per_second],
        ["Inbound discards", selectedMetrics.in_discards_per_second],
        ["Outbound discards", selectedMetrics.out_discards_per_second],
      ].map(([name, series]) => ({
        name,
        type: "line",
        showSymbol: false,
        data: (series as InterfaceMetrics["in_errors_per_second"]).map(
          (point) => [point.t * 1000, point.value],
        ),
      })),
    });
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [selectedMetrics]);

  const saveOverride = async (item: NetworkInterface) => {
    setSavingSpeed(true);
    setSaveError(null);
    try {
      const response = await api.PATCH(
        "/api/v1/devices/{device_id}/interfaces/{interface_id}",
        {
          params: {
            path: { device_id: deviceId, interface_id: item.id },
          },
          body: {
            speed_override_bps: speedOverride
              ? Number(speedOverride) * 1_000_000
              : null,
          },
        },
      );
      if (response.error) throw new Error(errorMessage(response.error));
      await queryClient.invalidateQueries({
        queryKey: ["v1-device-interfaces", deviceId],
      });
      setEditingInterfaceId(null);
    } catch (reason: unknown) {
      setSaveError(errorMessage(reason));
    } finally {
      setSavingSpeed(false);
    }
  };

  const device = deviceQuery.data;
  const status = statusQuery.data?.[deviceId];
  const liveState =
    status?.up == null ? "unknown" : status.up ? "online" : "offline";
  const latestLatency = metricsQuery.data?.latency.at(-1)?.value;
  const latestLoss = metricsQuery.data?.packet_loss_percent.at(-1)?.value;
  const bandwidthSummary = bandwidthQuery.data?.summary;
  const bandwidthSamples = bandwidthQuery.data
    ? Math.max(
        bandwidthQuery.data.in_bits_per_second.length,
        bandwidthQuery.data.out_bits_per_second.length,
        bandwidthQuery.data.in_utilization_percent.length,
        bandwidthQuery.data.out_utilization_percent.length,
      )
    : 0;
  const upCount = interfaces.filter((item) => item.oper_status === 1).length;
  const memoryUsage = device
    ? formatMemory(device.memory_used_bytes, device.memory_total_bytes)
    : "—";
  const inErrors = interfaces.reduce(
    (total, item) => total + (item.last_in_errors ?? 0) + (item.last_out_errors ?? 0),
    0,
  );
  const crcErrors = interfaces.reduce(
    (total, item) => total + (item.last_crc_errors ?? 0),
    0,
  );
  const discards = interfaces.reduce(
    (total, item) =>
      total + (item.last_in_discards ?? 0) + (item.last_out_discards ?? 0),
    0,
  );
  const totalSpeed = interfaces.reduce(
    (total, item) => total + (item.speed_override_bps ?? item.speed_bps ?? 0),
    0,
  );
  const peakPortUtilization = peakUtilization(summaryQuery.data ?? []);
  const hardwareHealth =
    device?.fans_ok == null && device?.power_supplies_ok == null
      ? "—"
      : device.fans_ok === false || device.power_supplies_ok === false
        ? "Alert"
        : "Normal";
  const healthTiles =
    device?.device_type === "switch"
      ? [
          ["Ports up", `${upCount} / ${interfaces.length}`],
          ["Peak port utilization", formatPercent(peakPortUtilization)],
          ["Errors", inErrors.toLocaleString()],
          ["CRC/FCS errors", crcErrors.toLocaleString()],
          ["Discards", discards.toLocaleString()],
          ["Port speed", totalSpeed > 0 ? formatSpeed(totalSpeed) : "—"],
          ["Hardware health", hardwareHealth],
          [
            "Temperature",
            device.temperature_celsius == null
              ? "—"
              : `${device.temperature_celsius} °C`,
          ],
        ]
      : [
          [
            "Availability",
            liveState === "online" ? "Up" : liveState === "offline" ? "Down" : "No data",
          ],
          [
            "CPU",
            device?.cpu_usage_percent == null
              ? "—"
              : `${Number(device.cpu_usage_percent.toFixed(1))}%`,
          ],
          ["Memory", memoryUsage],
          [
            "In / out",
            `${formatMbps(bandwidthSummary?.current_in_bits_per_second)} / ${formatMbps(bandwidthSummary?.current_out_bits_per_second)}`,
          ],
          ["Interface utilization", formatPercent(peakPortUtilization)],
          [showLoss ? "Packet loss" : "Latency", showLoss ? formatPercent(latestLoss) : formatLatency(latestLatency)],
          [
            "Errors / discards",
            `${inErrors.toLocaleString()} / ${discards.toLocaleString()}`,
          ],
          [
            "Temperature",
            device?.temperature_celsius == null
              ? "—"
              : `${device.temperature_celsius} °C`,
          ],
        ];
  healthTiles.push(
    [
      "Fan health",
      device?.fans_ok == null ? "—" : device.fans_ok ? "Normal" : "Alert",
    ],
    [
      "Power supplies",
      device?.power_supplies_ok == null
        ? "—"
        : device.power_supplies_ok
          ? "Normal"
          : "Alert",
    ],
  );
  if (device?.fan_speed_rpm != null) {
    healthTiles.push(["Fan speed", `${device.fan_speed_rpm} RPM`]);
  }

  if (deviceQuery.isPending) {
    return <section className="page-section muted">Loading device…</section>;
  }
  if (deviceQuery.error || !device) {
    return (
      <section className="page-section">
        <p className="banner banner-error">
          {errorMessage(deviceQuery.error ?? "Device not found")}
        </p>
        <button className="button" onClick={onBack}>
          Back to inventory
        </button>
      </section>
    );
  }

  const rangeLabel = REGISTRY_RANGE_OPTIONS.find((r) => r.hours === rangeHours)?.label ?? "24 hours";

  // Map metric queries to metric configs
  const metricData = METRICS.map((metric, index) => ({
    metric,
    data: metricQueries[index].data,
    isLoading: metricQueries[index].isLoading,
    error: metricQueries[index].error,
  }));
  const graphsUpdating =
    metricQueries.some((query) => query.isFetching) ||
    metricsQuery.isFetching ||
    interfacesQuery.isFetching ||
    summaryQuery.isFetching ||
    linkMetricsQuery.isFetching ||
    bandwidthQuery.isFetching;
  const graphStatus = graphsUpdating
    ? "Updating graphs"
    : liveConnection === "live"
      ? "Live updates"
      : "Auto-refresh";

  return (
    <ErrorBoundary
      fallback={
        <section className="page-section">
          <p className="banner banner-error" role="alert">
            Failed to load device detail. Check console for details.
          </p>
        </section>
      }
    >
      <section className="page-section">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            INVENTORY <span> / </span> DEVICE DETAIL
          </p>
          <div className="device-title-row">
            <h1>{device.name}</h1>
            <span className={`status status-${liveState}`}>
              <span className="status-dot" />
              {liveState === "online"
                ? "Up"
                : liveState === "offline"
                  ? "Down"
                  : "No data"}
            </span>
          </div>
          <p className="subtitle">
            Stable ID <span className="mono">{device.id}</span>
          </p>
        </div>
        <div className="detail-actions">
          <button className="button" onClick={onBack}>Back</button>
          {canManage && (
            <button
              className="button button-primary"
              onClick={() => onEdit(device.id)}
            >
              Edit device
            </button>
          )}
        </div>
      </div>

      <div className="metric-grid-section">
        <div className="graph-controls">
          <RangeSelector onChange={handleRangeChange} />
          <span
            className={`graph-live-status${graphsUpdating ? " is-updating" : liveConnection === "live" ? "" : " is-connecting"}`}
            role="status"
          >
            <span className="graph-live-dot" />
            {graphStatus}
          </span>
        </div>
        <div className="metric-tiles-grid">
          {metricData.map(({ metric, data, isLoading, error }) => (
            <MetricGraphTile
              key={metric.key}
              metric={metric}
              data={data ?? null}
              isLoading={isLoading}
              error={error as Error | null}
              rangeLabel={rangeLabel}
            />
          ))}
          {hostMetricsQuery.data?.available && (
            <MetricGraphTile
              metric={HOST_CPU_TEMPERATURE_METRIC}
              data={{
                metric_key: "host_cpu_temperature",
                unit: "°C",
                step_seconds: hostMetricsQuery.data.step_seconds ?? 300,
                range_seconds:
                  hostMetricsQuery.data.range_seconds ?? rangeHours * 3600,
                current:
                  hostMetricsQuery.data.cpu_temperature_celsius ?? null,
                points: hostMetricsQuery.data.cpu_history ?? [],
                observed_at: hostMetricsQuery.data.last_read_at ?? null,
                stale: false,
              }}
              isLoading={hostMetricsQuery.isLoading}
              error={hostMetricsQuery.error as Error | null}
              rangeLabel={rangeLabel}
            />
          )}
        </div>
        <DeviceFactsPanel device={device} />
        <HostSensorsPanel metrics={hostMetricsQuery.data ?? { available: false }} />
        <NotCollectedList
          device={device}
          hostTemperatureCelsius={
            hostMetricsQuery.data?.available
              ? hostMetricsQuery.data.cpu_temperature_celsius
              : null
          }
        />
      </div>

      {device.basic_metrics_only && (
        <p className="banner banner-warning" role="status">
          Basic metrics only — no monitoring profile matched this device, so
          only standard interface counters are collected.{" "}
          <button className="link-button" onClick={onCoverage}>
            View profile coverage
          </button>
        </p>
      )}
      {interfacesQuery.error && (
        <p className="banner banner-error">
          Interfaces unavailable: {errorMessage(interfacesQuery.error)}
        </p>
      )}
      {summaryQuery.error && (
        <p className="banner banner-error">
          Interface rates unavailable: {errorMessage(summaryQuery.error)}
        </p>
      )}

      <div className="section-heading chart-heading">
        <h2>Device bandwidth</h2>
      </div>
      {bandwidthQuery.error ? (
        <p className="banner banner-error">
          Device bandwidth unavailable: {errorMessage(bandwidthQuery.error)}
        </p>
      ) : bandwidthQuery.isPending ? (
        <p className="muted">Loading device bandwidth…</p>
      ) : (
        <>
          <p className="muted">
            Current: {formatMbps(bandwidthSummary?.current_in_bits_per_second)} in
            / {formatMbps(bandwidthSummary?.current_out_bits_per_second)} out ·
            Peak: {formatMbps(bandwidthSummary?.peak_in_bits_per_second)} in
            / {formatMbps(bandwidthSummary?.peak_out_bits_per_second)} out ·
            Peak port utilization {formatPercent(peakPortUtilization)}
          </p>
          {bandwidthSamples > 0 ? (
            <div
              className="echarts-container"
              ref={bandwidthChartElement}
              role="img"
              aria-label={`${device.name} aggregate bandwidth and utilization`}
            />
          ) : (
            <p className="muted">
              No interface telemetry in this range. Bandwidth and utilization
              are polled over SNMP; ping-only devices have no samples.
            </p>
          )}
        </>
      )}

      <div className="section-heading chart-heading">
        <h2>Interfaces</h2>
        <div className="interface-controls">
          {interfaces.length > 0 && (
            <button
              className="button button-small"
              aria-expanded={showInterfaces}
              onClick={() => setShowInterfaces((value) => !value)}
            >
              {showInterfaces
                ? "Hide interfaces"
                : `Show all interfaces (${interfaces.length})`}
            </button>
          )}
          {interfaces.length > 0 && (
            <label className="range-picker">
              Bandwidth interface
              <select
                value={effectiveInterfaceId ?? ""}
                onChange={(event) =>
                  setSelectedInterfaceId(Number(event.target.value))
                }
              >
                {interfaces.map((item) => (
                  <option value={item.id} key={item.id}>
                    {interfaceLabel(item)}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      </div>
      {saveError && <p className="banner banner-error">{saveError}</p>}
      {interfacesQuery.isPending ? (
        <p className="muted">Loading interfaces…</p>
      ) : interfaces.length === 0 ? (
        <p className="muted">No interfaces have been collected yet.</p>
      ) : showInterfaces ? (
        <div className="table-wrap">
        <table className="device-table interface-table">
            <thead>
              <tr>
                <th>Interface</th>
                <th>Admin / oper</th>
                <th>Connected to</th>
                <th>Effective speed</th>
                <th>In / out</th>
                <th>Utilization</th>
                <th>Errors / CRC / discards</th>
              </tr>
            </thead>
            <tbody>
              {interfaces.map((item) => {
                const summary = summaryById.get(item.id);
                const speed = item.speed_override_bps ?? item.speed_bps;
                const attachments =
                  connectivityById.get(item.id)?.attachments ?? [];
                const attachmentText = attachments
                  .map((attachment) => attachmentLabel(attachment))
                  .join(", ");
                return (
                  <tr
                    key={item.id}
                    className={item.id === effectiveInterfaceId ? "selected-row" : ""}
                    onClick={() => setSelectedInterfaceId(item.id)}
                  >
                    <td>
                      <button
                        className="interface-select"
                        onClick={() => setSelectedInterfaceId(item.id)}
                      >
                        {item.name}
                      </button>
                      {item.description && (
                        <small className="muted">{item.description}</small>
                      )}
                    </td>
                    <td>{statusLabel(item.admin_status)} / {statusLabel(item.oper_status)}</td>
                    <td>
                      {attachments.length === 0 ? (
                        <span className="muted">—</span>
                      ) : (
                        <span title={attachmentText}>
                          {attachments
                            .slice(0, 3)
                            .map((attachment) => attachmentLabel(attachment))
                            .join(", ")}
                          {attachments.length > 3
                            ? ` +${attachments.length - 3}`
                            : ""}
                        </span>
                      )}
                    </td>
                    <td>
                      {editingInterfaceId === item.id ? (
                        <div className="speed-editor">
                          <input
                            aria-label={`Speed override for ${item.name} in Mbps`}
                            type="number"
                            min="1"
                            value={speedOverride}
                            placeholder={
                              item.speed_bps == null
                                ? ""
                                : String(Math.round(item.speed_bps / 1_000_000))
                            }
                            onChange={(event) => setSpeedOverride(event.target.value)}
                          />
                          <button
                            className="button button-small"
                            disabled={savingSpeed}
                            onClick={() => void saveOverride(item)}
                          >
                            Save
                          </button>
                          <button
                            className="button button-small"
                            disabled={savingSpeed}
                            onClick={() => setEditingInterfaceId(null)}
                          >
                            Cancel
                          </button>
                        </div>
                      ) : canManage ? (
                        <button
                          className="interface-select"
                          title="Edit manual speed override"
                          onClick={(event) => {
                            event.stopPropagation();
                            setSpeedOverride(
                              item.speed_override_bps == null
                                ? ""
                                : String(
                                    Math.round(item.speed_override_bps / 1_000_000),
                                  ),
                            );
                            setEditingInterfaceId(item.id);
                          }}
                        >
                          {formatSpeed(speed)} <small>edit</small>
                        </button>
                      ) : (
                        <span>{formatSpeed(speed)}</span>
                      )}
                    </td>
                    <td>{formatMbps(summary?.current_in_bits_per_second)} / {formatMbps(summary?.current_out_bits_per_second)}</td>
                    <td>{formatPercent(summary?.in_utilization_percent)} / {formatPercent(summary?.out_utilization_percent)}</td>
                    <td>
                      {item.last_in_errors ?? 0} / {item.last_out_errors ?? 0} ·{" "}
                      {item.last_crc_errors ?? 0} · {item.last_in_discards ?? 0} / {item.last_out_discards ?? 0}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}

      {selectedInterface && (
        <>
          <div className="section-heading chart-heading">
            <h2>
              Bandwidth ·{" "}
              {selectedInterface.description ?? selectedInterface.name}
            </h2>
            <span className="muted">
              Range: {range.label} · Current:{" "}
              {formatMbps(selectedSummary?.current_in_bits_per_second)} in /{" "}
              {formatMbps(selectedSummary?.current_out_bits_per_second)} out ·
              Peak:{" "}
              {formatMbps(selectedMetrics?.summary.peak_in_bits_per_second)} in /{" "}
              {formatMbps(selectedMetrics?.summary.peak_out_bits_per_second)} out
            </span>
          </div>
          {linkMetricsQuery.error && (
            <p className="banner banner-error">
              Interface metrics unavailable: {errorMessage(linkMetricsQuery.error)}
            </p>
          )}
          {selectedMetrics ? (
            <>
              <div
                className="echarts-container"
                ref={trafficChartElement}
                role="img"
                aria-label={`${selectedInterface.name} bandwidth and utilization`}
              />
              <h3 className="section-subheading">Errors and discards</h3>
              <div
                className="echarts-container"
                ref={errorChartElement}
                role="img"
                aria-label={`${selectedInterface.name} errors and discards`}
              />
            </>
          ) : (
            <p className="muted">Loading interface metrics…</p>
          )}
        </>
      )}

      {metricsQuery.error && (
        <p className="banner banner-error">
          Reachability metrics unavailable: {errorMessage(metricsQuery.error)}
        </p>
      )}
      <div className="section-heading chart-heading">
        <h2>Reachability history</h2>
        <label className="range-picker">
          Range
          <select
            value={reachabilityRangeMinutes}
            onChange={(event) =>
              setReachabilityRangeMinutes(Number(event.target.value))
            }
          >
            <option value={60}>1 hour</option>
            <option value={360}>6 hours</option>
            <option value={1440}>24 hours</option>
          </select>
        </label>
      </div>
      {metricsQuery.isPending ? (
        <p className="muted">Loading reachability history…</p>
      ) : (
        <div
          className="echarts-container"
          ref={reachabilityChartElement}
          role="img"
          aria-label="Latency and packet loss time series"
        />
      )}
      <p className="muted v1-device-meta">
        Role: {device.device_type} · OS: {formatOsFamily(device.os_family)} · MAC:{" "}
        {device.mac_address ?? "Not recorded"} · Parent:{" "}
        {device.parent_name ?? "None"} ·{" "}
        {device.active ? "Polling enabled" : "Polling paused"}
      </p>
    </section>
    </ErrorBoundary>
  );
}

export default DeviceDetailV1;
