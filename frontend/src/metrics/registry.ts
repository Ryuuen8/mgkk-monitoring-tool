export type ChartType = "line" | "dual-line" | "availability" | "circle";

export interface MetricEntry {
  key: string;
  label: string;
  unit: string;
  chartType: ChartType;
  span2: boolean;
  color: string;
  format: (v: number | null) => string;
  yAxisMin?: number;
  yAxisMax?: number;
  accessibleSummary: (current: number | null, points: Array<{ t: number; value: number | null }>) => string;
}

export const METRICS: MetricEntry[] = [
  {
    key: "bandwidth",
    label: "In / out",
    unit: "Mbps",
    chartType: "dual-line",
    span2: true,
    color: "#4ae3a2",
    format: (v) => (v == null ? "—" : v.toFixed(2)),
    accessibleSummary: (current, points) => {
      const valid = points.filter((p) => p.value != null);
      if (valid.length === 0) return "In / out: no data";
      const trend = valid.length > 1 && valid[valid.length - 1].value! > valid[0].value! ? "increasing" : "decreasing";
      return `In / out: ${current?.toFixed(2) ?? "—"} Mbps, ${trend} over range`;
    },
  },
  {
    key: "utilization",
    label: "Interface utilization",
    unit: "%",
    chartType: "line",
    span2: false,
    color: "#8ab4ff",
    format: (v) => (v == null ? "—" : v.toFixed(1)),
    yAxisMin: 0,
    yAxisMax: 100,
    accessibleSummary: (current, points) => {
      const valid = points.filter((p) => p.value != null);
      if (valid.length === 0) return "Interface utilization: no data";
      const trend = valid.length > 1 && valid[valid.length - 1].value! > valid[0].value! ? "increasing" : "decreasing";
      return `Interface utilization: ${current?.toFixed(1) ?? "—"}%, ${trend} over range`;
    },
  },
  {
    key: "cpu",
    label: "CPU",
    unit: "%",
    chartType: "circle",
    span2: false,
    color: "#f2d98a",
    format: (v) => (v == null ? "—" : Math.round(v).toString()),
    yAxisMin: 0,
    yAxisMax: 100,
    accessibleSummary: (current, points) => {
      const valid = points.filter((p) => p.value != null);
      if (valid.length === 0) return "CPU: no data";
      const trend = valid.length > 1 && valid[valid.length - 1].value! > valid[0].value! ? "increasing" : "decreasing";
      return `CPU: ${current != null ? Math.round(current) + "%" : "—"}, ${trend} over range`;
    },
  },
  {
    key: "memory",
    label: "Memory",
    unit: "%",
    chartType: "circle",
    span2: false,
    color: "#c9a7ff",
    format: (v) => (v == null ? "—" : Math.round(v).toString()),
    yAxisMin: 0,
    yAxisMax: 100,
    accessibleSummary: (current, points) => {
      const valid = points.filter((p) => p.value != null);
      if (valid.length === 0) return "Memory: no data";
      const trend = valid.length > 1 && valid[valid.length - 1].value! > valid[0].value! ? "increasing" : "decreasing";
      return `Memory: ${current != null ? Math.round(current) + "%" : "—"}, ${trend} over range`;
    },
  },
  {
    key: "latency",
    label: "Latency",
    unit: "ms",
    chartType: "line",
    span2: false,
    color: "#4ae3a2",
    format: (v) => (v == null ? "—" : v.toFixed(1)),
    accessibleSummary: (current, points) => {
      const valid = points.filter((p) => p.value != null);
      if (valid.length === 0) return "Latency: no data";
      const trend = valid.length > 1 && valid[valid.length - 1].value! > valid[0].value! ? "increasing" : "decreasing";
      return `Latency: ${current?.toFixed(1) ?? "—"} ms, ${trend} over range`;
    },
  },
  {
    key: "availability",
    label: "Availability",
    unit: "",
    chartType: "availability",
    span2: false,
    color: "#4ae3a2",
    format: (v) => (v == null ? "—" : v >= 1 ? "Up" : "Down"),
    accessibleSummary: (current, points) => {
      const valid = points.filter((p) => p.value != null);
      if (valid.length === 0) return "Availability: no data";
      const upCount = valid.filter((p) => p.value === 1).length;
      const pct = Math.round((upCount / valid.length) * 100);
      return `Availability: ${pct}% up (${current === 1 ? "Up" : current === 0 ? "Down" : "Unknown"})`;
    },
  },
  {
    key: "errors_discards",
    label: "Errors / discards",
    unit: "count",
    chartType: "line",
    span2: false,
    color: "#ff7b72",
    format: (v) => (v == null ? "—" : Math.round(v).toString()),
    yAxisMin: 0,
    accessibleSummary: (current, points) => {
      const valid = points.filter((p) => p.value != null);
      if (valid.length === 0) return "Errors / discards: no data";
      const total = valid.reduce((sum, p) => sum + (p.value ?? 0), 0);
      return `Errors / discards: ${current != null ? Math.round(current) : "—"} current, ${total} total in range`;
    },
  },
];

export const NOT_COLLECTED = ["Temperature", "Fan health", "Power supplies", "Voltage"];

export const RANGE_OPTIONS = [
  { hours: 1, label: "1 hour" },
  { hours: 24, label: "24 hours" },
  { hours: 168, label: "7 days" },
  { hours: 720, label: "30 days" },
] as const;

export type RangeOption = (typeof RANGE_OPTIONS)[number];