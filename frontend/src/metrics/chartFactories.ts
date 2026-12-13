import type { EChartsCoreOption, SeriesOption } from "echarts";
import { mergeTheme } from "./echartsTheme";

export interface MetricPoint {
  t: number;
  value: number | null;
}

const AXIS_FONT = "DM Mono, ui-monospace, Consolas, monospace";

/** Short tick text. The unit stays on the axis name, not on every number. */
export function formatAxisNumber(value: number): string {
  if (!Number.isFinite(value)) return "";
  const abs = Math.abs(value);
  if (abs >= 100 || Number.isInteger(value)) return String(Math.round(value));
  if (abs >= 1) {
    const rounded = Math.round(value * 10) / 10;
    return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
  }
  return (Math.round(value * 100) / 100).toFixed(2).replace(/0$/, "");
}

const LINE_GRID = { left: 4, right: 8, top: 28, bottom: 22, containLabel: true };

function valueAxis(options: { name?: string; min?: number; max?: number }) {
  return {
    type: "value" as const,
    name: options.name,
    min: options.min,
    max: options.max,
    nameLocation: "end" as const,
    nameGap: 8,
    splitNumber: 4,
    nameTextStyle: {
      color: "#7e8b96",
      fontSize: 10,
      fontFamily: AXIS_FONT,
      align: "left" as const,
      padding: [0, 0, 0, 2],
    },
    axisLabel: {
      formatter: (value: number) => formatAxisNumber(value),
      hideOverlap: true,
      margin: 8,
      fontSize: 11,
      fontFamily: AXIS_FONT,
      color: "#9aa7b2",
    },
  };
}

const TIME_AXIS = {
  type: "time" as const,
  axisLabel: { hideOverlap: true, margin: 8 },
};

export function makeCircleChart(
  points: MetricPoint[],
  options: {
    color?: string;
    unit?: string;
    clockwise?: boolean;
    startAngle?: number;
    min?: number;
    max?: number;
  } = {}
): EChartsCoreOption {
  const {
    color = "#4ae3a2",
    unit = "%",
    clockwise = true,
    startAngle = 90,
    min = 0,
    max = 100,
  } = options;

  // Get the latest value
  const latestValue = points.filter((p) => p.value != null).at(-1)?.value ?? 0;
  const percent = Math.max(min, Math.min(max, latestValue));

  const series: SeriesOption = {
    name: "Progress",
    type: "pie",
    radius: ["60%", "85%"],
    startAngle,
    clockwise,
    itemStyle: {
      borderWidth: 2,
      borderColor: "transparent",
    },
    label: {
      show: true,
      position: "center",
      formatter: `{a|${Math.round(percent)}}{b|${unit}}`,
      rich: {
        a: {
          fontSize: 28,
          fontWeight: 600,
          color: "#e6edf3",
          fontFamily: "DM Mono, monospace",
        },
        b: {
          fontSize: 12,
          color: "#a7bab2",
          padding: [4, 0, 0, 0],
        },
      },
    },
    data: [
      {
        value: percent,
        name: "Used",
        itemStyle: { color },
      },
      {
        value: max - percent,
        name: "Remaining",
        itemStyle: { color: "rgba(255,255,255,0.06)" },
      },
    ],
  };

  return mergeTheme(
    {
      series: [series],
      tooltip: {
        show: false,
      },
      legend: { show: false },
    },
    { cartesian: false },
  );
}

export function makeLineChart(
  points: MetricPoint[],
  options: {
    color?: string;
    yAxisName?: string;
    yAxisMin?: number;
    yAxisMax?: number;
    unit?: string;
    showSymbol?: boolean;
    smooth?: boolean;
    areaStyle?: boolean;
  } = {}
): EChartsCoreOption {
  const {
    color = "#4ae3a2",
    yAxisName,
    yAxisMin,
    yAxisMax,
    showSymbol = false,
    smooth = false,
    areaStyle = false,
  } = options;

  const data = points.map((p) => [p.t * 1000, p.value]);

  const series: SeriesOption = {
    name: yAxisName || "Value",
    type: "line",
    showSymbol,
    symbolSize: 4,
    smooth,
    lineStyle: {
      color,
      width: 2,
    },
    itemStyle: {
      color,
    },
    areaStyle: areaStyle
      ? {
          color: {
            type: "linear",
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: `${color}40` },
              { offset: 1, color: `${color}00` },
            ],
          },
        }
      : undefined,
    data,
  };

  return mergeTheme({
    grid: LINE_GRID,
    xAxis: TIME_AXIS,
    yAxis: valueAxis({ name: yAxisName, min: yAxisMin, max: yAxisMax }),
    series: [series],
  });
}

export function makeDualLineChart(
  inPoints: MetricPoint[],
  outPoints: MetricPoint[],
  options: {
    inColor?: string;
    outColor?: string;
    inLabel?: string;
    outLabel?: string;
    yAxisName?: string;
    yAxisMin?: number;
    yAxisMax?: number;
    unit?: string;
    showSymbol?: boolean;
  } = {}
): EChartsCoreOption {
  const {
    inColor = "#4ae3a2",
    outColor = "#e7aa64",
    inLabel = "Inbound",
    outLabel = "Outbound",
    yAxisName,
    yAxisMin,
    yAxisMax,
    showSymbol = false,
  } = options;

  const inData = inPoints.map((p) => [p.t * 1000, p.value]);
  const outData = outPoints.map((p) => [p.t * 1000, p.value]);

  const inSeries: SeriesOption = {
    name: inLabel,
    type: "line",
    showSymbol,
    symbolSize: 4,
    smooth: false,
    lineStyle: {
      color: inColor,
      width: 2,
    },
    itemStyle: {
      color: inColor,
    },
    data: inData,
  };

  const outSeries: SeriesOption = {
    name: outLabel,
    type: "line",
    showSymbol,
    symbolSize: 4,
    smooth: false,
    lineStyle: {
      color: outColor,
      width: 2,
      type: "dashed",
    },
    itemStyle: {
      color: outColor,
    },
    data: outData,
  };

  return mergeTheme({
    grid: LINE_GRID,
    xAxis: TIME_AXIS,
    yAxis: valueAxis({ name: yAxisName, min: yAxisMin, max: yAxisMax }),
    series: [inSeries, outSeries],
  });
}

export function makeAvailabilityChart(
  points: MetricPoint[],
  options: {
    upColor?: string;
    downColor?: string;
    unknownColor?: string;
    bucketLabel?: string;
  } = {}
): EChartsCoreOption {
  const { upColor = "#4ae3a2", downColor = "#ff7b72", unknownColor = "#84919c", bucketLabel = "Availability" } = options;

  const data = points.map((p, index) => ({
    value: [p.t * 1000, index],
    itemStyle: {
      color: p.value == null ? unknownColor : p.value >= 1 ? upColor : downColor,
    },
    // Store original value for tooltip
    rawValue: p.value,
  }));

  return mergeTheme({
    grid: { left: 4, right: 4, top: 6, bottom: 6 },
    xAxis: {
      type: "time",
      axisLabel: { show: false },
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { show: false },
    },
    yAxis: {
      type: "category",
      data: [bucketLabel],
      axisLabel: { show: false },
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { show: false },
    },
    tooltip: {
      trigger: "item",
      formatter: (params: { data?: { rawValue?: number | null; value?: unknown[] } }) => {
        const raw = params.data?.rawValue;
        const state = raw == null ? "No data" : raw >= 1 ? "Up" : "Down";
        const time = new Date((params.data?.value?.[0] as number) ?? Date.now()).toLocaleString();
        return `<strong>${time}</strong><br/>${state}`;
      },
    },
    series: [
      {
        name: bucketLabel,
        type: "bar",
        barWidth: 8,
        barCategoryGap: "0%",
        label: { show: false },
        emphasis: { disabled: true },
        data,
      },
    ],
  });
}

export function makeDualLineWithUtilizationChart(
  inPoints: MetricPoint[],
  outPoints: MetricPoint[],
  inUtilPoints: MetricPoint[],
  outUtilPoints: MetricPoint[],
  options: {
    inColor?: string;
    outColor?: string;
    inUtilColor?: string;
    outUtilColor?: string;
    showSymbol?: boolean;
  } = {}
): EChartsCoreOption {
  const {
    inColor = "#4ae3a2",
    outColor = "#e7aa64",
    inUtilColor = "#70a9e8",
    outUtilColor = "#ce7f91",
  } = options;

  const inData = inPoints.map((p) => [p.t * 1000, p.value]);
  const outData = outPoints.map((p) => [p.t * 1000, p.value]);
  const inUtilData = inUtilPoints.map((p) => [p.t * 1000, p.value]);
  const outUtilData = outUtilPoints.map((p) => [p.t * 1000, p.value]);

  const sparse = Math.max(inPoints.length, outPoints.length, inUtilPoints.length, outUtilPoints.length) < 3;

  return mergeTheme({
    grid: { left: 56, right: 56, top: 28, bottom: 28 },
    xAxis: { type: "time" },
    yAxis: [
      {
        type: "value",
        name: "Mbps",
        axisLabel: { formatter: (value: number) => formatAxisNumber(value), hideOverlap: true },
        splitLine: { lineStyle: { color: "#28323c" } },
      },
      {
        type: "value",
        name: "Utilization %",
        min: 0,
        max: 100,
        axisLabel: { formatter: (value: number) => formatAxisNumber(value), hideOverlap: true },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: "Inbound",
        type: "line",
        showSymbol: sparse,
        symbolSize: 4,
        smooth: false,
        yAxisIndex: 0,
        lineStyle: { color: inColor, width: 2 },
        itemStyle: { color: inColor },
        data: inData,
      },
      {
        name: "Outbound",
        type: "line",
        showSymbol: sparse,
        symbolSize: 4,
        smooth: false,
        yAxisIndex: 0,
        lineStyle: { color: outColor, width: 2, type: "dashed" },
        itemStyle: { color: outColor },
        data: outData,
      },
      {
        name: "Inbound utilization",
        type: "line",
        showSymbol: sparse,
        symbolSize: 4,
        smooth: false,
        yAxisIndex: 1,
        lineStyle: { color: inUtilColor, width: 1 },
        itemStyle: { color: inUtilColor },
        data: inUtilData,
      },
      {
        name: "Outbound utilization",
        type: "line",
        showSymbol: sparse,
        symbolSize: 4,
        smooth: false,
        yAxisIndex: 1,
        lineStyle: { color: outUtilColor, width: 1, type: "dashed" },
        itemStyle: { color: outUtilColor },
        data: outUtilData,
      },
    ],
  });
}

export function makeErrorDiscardsChart(
  errorPoints: MetricPoint[],
  discardPoints: MetricPoint[],
  options: {
    errorColor?: string;
    discardColor?: string;
    errorLabel?: string;
    discardLabel?: string;
  } = {}
): EChartsCoreOption {
  const {
    errorColor = "#ff7b72",
    discardColor = "#ce7f91",
    errorLabel = "Errors",
    discardLabel = "Discards",
  } = options;

  const errorData = errorPoints.map((p) => [p.t * 1000, p.value]);
  const discardData = discardPoints.map((p) => [p.t * 1000, p.value]);

  return mergeTheme({
    grid: { left: 56, right: 12, top: 28, bottom: 28 },
    xAxis: { type: "time" },
    yAxis: {
      type: "value",
      name: "Count / interval",
      min: 0,
      axisLabel: { formatter: (value: number) => formatAxisNumber(value), hideOverlap: true },
    },
    series: [
      {
        name: errorLabel,
        type: "line",
        showSymbol: false,
        smooth: false,
        lineStyle: { color: errorColor, width: 2 },
        itemStyle: { color: errorColor },
        data: errorData,
      },
      {
        name: discardLabel,
        type: "line",
        showSymbol: false,
        smooth: false,
        lineStyle: { color: discardColor, width: 2, type: "dashed" },
        itemStyle: { color: discardColor },
        data: discardData,
      },
    ],
  });
}