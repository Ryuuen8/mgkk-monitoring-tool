import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { LineChart, BarChart, PieChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  TooltipComponent,
  TitleComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { type MetricEntry } from "../metrics/registry";
import { type MetricPoint } from "../metrics/chartFactories";
import {
  makeLineChart,
  makeDualLineChart,
  makeAvailabilityChart,
  makeCircleChart,
} from "../metrics/chartFactories";

echarts.use([LineChart, BarChart, PieChart, GridComponent, LegendComponent, TooltipComponent, TitleComponent, CanvasRenderer]);

interface DeviceMetricResponse {
  metric_key: string;
  unit: string;
  step_seconds: number;
  range_seconds: number;
  current: number | null;
  points: MetricPoint[];
  observed_at?: string | null;
  stale?: boolean;
}

interface MetricGraphTileProps {
  metric: MetricEntry;
  data: DeviceMetricResponse | null;
  isLoading: boolean;
  error: Error | null;
  rangeLabel: string;
}

export function MetricGraphTile({
  metric,
  data,
  isLoading,
  error,
  rangeLabel,
}: MetricGraphTileProps) {
  const chartRef = useRef<HTMLDivElement>(null);
  const chartInstanceRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const element = chartRef.current;
    if (!element || !data || isLoading) return;

    let chart: echarts.ECharts | null = null;
    try {
      chart = echarts.init(element);
      chartInstanceRef.current = chart;

      let option: echarts.EChartsCoreOption;

      const points = data.points;

      switch (metric.chartType) {
        case "dual-line": {
          const inPoints = points;
          const outPoints = points;
          option = makeDualLineChart(inPoints, outPoints, {
            inColor: metric.color,
            outColor: metric.color === "#4ae3a2" ? "#e7aa64" : metric.color,
            inLabel: "Inbound",
            outLabel: "Outbound",
            yAxisName: metric.unit,
            unit: metric.unit === "Mbps" ? " Mbps" : metric.unit === "%" ? "%" : "",
            showSymbol: points.length < 30,
          });
          break;
        }
        case "availability": {
          option = makeAvailabilityChart(points, {
            upColor: "#4ae3a2",
            downColor: "#ff7b72",
            unknownColor: "#84919c",
            bucketLabel: metric.label,
          });
          break;
        }
        case "circle": {
          const currentValue = data.stale ? null : data.current;
          option = makeCircleChart(
            currentValue == null ? [] : [{ t: Date.now(), value: currentValue }],
            {
              color: metric.color,
              unit: metric.unit,
              min: metric.yAxisMin ?? 0,
              max: metric.yAxisMax ?? 100,
            },
          );
          break;
        }
        default: {
          const yAxisMin = metric.yAxisMin;
          const yAxisMax = metric.yAxisMax;
          option = makeLineChart(points, {
            color: metric.color,
            yAxisName: metric.unit,
            yAxisMin,
            yAxisMax,
            unit: metric.unit === "ms" ? " ms" : metric.unit === "%" ? "%" : metric.unit === "Mbps" ? " Mbps" : "",
            showSymbol: points.length < 30,
          });
          break;
        }
      }

      chart.setOption(option);

      const resize = () => chart?.resize();
      window.addEventListener("resize", resize);
      return () => {
        window.removeEventListener("resize", resize);
        chart?.dispose();
        chartInstanceRef.current = null;
      };
    } catch (err) {
      console.error("Failed to initialize chart:", err);
      chart?.dispose();
      chartInstanceRef.current = null;
    }
  }, [data, isLoading, metric]);

  const isStale = data?.stale === true;
  const displayValue = data && !isStale ? metric.format(data.current) : "—";

  if (isLoading) {
    return (
      <article className={`metric-graph-tile loading${metric.chartType === "availability" ? " compact" : ""}`} style={{ gridColumn: metric.span2 ? "span 2" : "span 1" }}>
        <div className="metric-graph-skeleton">
          <div className="skeleton-label" />
          <div className="skeleton-value" />
          <div className="skeleton-chart" />
          <div className="skeleton-caption" />
        </div>
      </article>
    );
  }

  if (error || !data || data.points.length === 0 || isStale) {
    const message = error
      ? "Unable to load metric"
      : isStale
        ? "Stale data"
        : "No data in range";
    return (
      <article className={`metric-graph-tile empty${metric.chartType === "availability" ? " compact" : ""}`} style={{ gridColumn: metric.span2 ? "span 2" : "span 1" }}>
        <span className="metric-label">{metric.label}</span>
        <span className="metric-value mono">{displayValue}</span>
        <div className="metric-chart-empty" role="img" aria-label={`${metric.label}: ${message}`}>
          <span className="metric-empty-text">{message}</span>
        </div>
        <span className="metric-caption muted">
          {isStale && data?.observed_at
            ? `Last updated ${new Date(data.observed_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`
            : message}
        </span>
        <div className="sr-only" aria-live="polite">
          {metric.accessibleSummary(null, [])}
        </div>
      </article>
    );
  }

  return (
    <article
      className={`metric-graph-tile${metric.chartType === "availability" ? " compact" : ""}`}
      style={{ gridColumn: metric.span2 ? "span 2" : "span 1" }}
      role="region"
      aria-label={`${metric.label} chart`}
    >
      <span className="metric-label">{metric.label}</span>
      <span className="metric-value mono">{displayValue} {metric.unit && metric.unit !== "" && metric.unit !== "count" ? metric.unit : ""}</span>
      <div
        className={`metric-chart${metric.chartType === "availability" ? " compact" : ""}`}
        ref={chartRef}
        role="img"
        aria-label={metric.accessibleSummary(data.current, data.points)}
        style={metric.chartType === "circle" ? { height: "160px" } : undefined}
      />
      <span className="metric-caption muted">
        {rangeLabel}
      </span>
      <div className="sr-only" aria-live="polite">
        {metric.accessibleSummary(data.current, data.points)}
      </div>
    </article>
  );
}