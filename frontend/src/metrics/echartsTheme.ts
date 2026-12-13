import type { EChartsCoreOption } from "echarts";

const baseTheme = {
  color: ["#4ae3a2", "#e7aa64", "#70a9e8", "#ce7f91", "#f2d98a", "#c9a7ff", "#ff7b72"],
  backgroundColor: "transparent",
  textStyle: {
    color: "#c3ccd4",
    fontFamily: "DM Sans, sans-serif",
  },
  grid: {
    left: 48,
    right: 24,
    top: 36,
    bottom: 32,
    containLabel: true,
  },
  xAxis: {
    type: "time" as const,
    axisLabel: {
      color: "#84919c",
      fontSize: 10,
      fontFamily: "DM Mono, monospace",
    },
    axisLine: {
      lineStyle: {
        color: "#35414c",
      },
    },
    splitLine: {
      show: false,
    },
    axisPointer: {
      lineStyle: {
        color: "#4a5661",
      },
    },
  },
  yAxis: {
    type: "value" as const,
    axisLabel: {
      color: "#84919c",
      fontSize: 10,
      fontFamily: "DM Mono, monospace",
    },
    axisLine: {
      lineStyle: {
        color: "#35414c",
      },
    },
    splitLine: {
      lineStyle: {
        color: "#28323c",
      },
    },
  },
  tooltip: {
    trigger: "axis" as const,
    axisPointer: {
      type: "cross" as const,
      lineStyle: {
        color: "#4a5661",
        width: 1,
      },
    },
    backgroundColor: "rgba(22, 27, 32, 0.95)",
    borderColor: "#35414c",
    borderWidth: 1,
    textStyle: {
      color: "#c3ccd4",
      fontSize: 11,
      fontFamily: "DM Sans, sans-serif",
    },
    formatter: (params: { value: unknown }) => {
      const value = params.value;
      return Array.isArray(value)
        ? value.map((v) => (v == null ? "—" : (v as number).toLocaleString())).join(", ")
        : value == null
          ? "—"
          : (value as number).toLocaleString();
    },
  },
  legend: {
    top: 4,
    textStyle: {
      color: "#9aa7b2",
      fontSize: 10,
    },
    itemWidth: 12,
    itemHeight: 8,
  },
  animation: false,
  animationDuration: 0,
} satisfies EChartsCoreOption;

export const ECHARTS_THEME = baseTheme as EChartsCoreOption;

function mergeAxis(base: object, override: unknown): object | object[] {
  if (Array.isArray(override)) {
    return override.map((item) => mergeAxis(base, item) as object);
  }
  if (!override || typeof override !== "object") {
    return { ...base };
  }
  const baseRecord = base as Record<string, unknown>;
  const over = override as Record<string, unknown>;
  const merged: Record<string, unknown> = { ...baseRecord, ...over };
  for (const key of ["axisLabel", "axisLine", "splitLine", "axisTick", "nameTextStyle", "axisPointer"]) {
    const baseChild = baseRecord[key];
    const overChild = over[key];
    if (
      baseChild &&
      typeof baseChild === "object" &&
      overChild &&
      typeof overChild === "object" &&
      !Array.isArray(overChild)
    ) {
      merged[key] = { ...(baseChild as object), ...(overChild as object) };
    }
  }
  return merged;
}

export function mergeTheme(
  options: EChartsCoreOption,
  { cartesian = true }: { cartesian?: boolean } = {},
): EChartsCoreOption {
  const merged: Record<string, unknown> = {
    color: options.color ?? baseTheme.color,
    backgroundColor: options.backgroundColor ?? baseTheme.backgroundColor,
    textStyle: { ...(baseTheme.textStyle as object), ...(options.textStyle as object) },
    tooltip: { ...(baseTheme.tooltip as object), ...(options.tooltip as object) },
    legend: { ...(baseTheme.legend as object), ...(options.legend as object) },
    animation: options.animation ?? baseTheme.animation,
    animationDuration: options.animationDuration ?? baseTheme.animationDuration,
    series: options.series,
  };
  if (cartesian) {
    merged.grid = { ...(baseTheme.grid as object), ...(options.grid as object) };
    merged.xAxis = mergeAxis(baseTheme.xAxis, options.xAxis);
    merged.yAxis = mergeAxis(baseTheme.yAxis, options.yAxis);
  }
  return merged as EChartsCoreOption;
}