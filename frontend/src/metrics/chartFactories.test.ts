import { describe, expect, it } from "vitest";
import { formatAxisNumber, makeCircleChart, makeLineChart } from "./chartFactories";
import { METRICS } from "./registry";

describe("CPU and memory circle charts", () => {
  it("assigns a circle chart to CPU and memory", () => {
    expect(METRICS.find((metric) => metric.key === "cpu")?.chartType).toBe("circle");
    expect(METRICS.find((metric) => metric.key === "memory")?.chartType).toBe("circle");
  });

  it("draws a ring and leaves out the time axes", () => {
    const option = makeCircleChart(
      [
        { t: 1, value: 10 },
        { t: 2, value: 42 },
      ],
      { color: "#f2d98a", unit: "%", max: 100 },
    );

    expect(option.xAxis).toBeUndefined();
    expect(option.yAxis).toBeUndefined();
    const series = option.series as Array<{
      type: string;
      radius: [string, string];
      data: Array<{ name: string; value: number }>;
    }>;
    expect(series).toHaveLength(1);
    expect(series[0].type).toBe("pie");
    expect(series[0].radius).toEqual(["60%", "85%"]);
    expect(series[0].data).toEqual([
      expect.objectContaining({ name: "Used", value: 42 }),
      expect.objectContaining({ name: "Remaining", value: 58 }),
    ]);
  });

  it("still keeps the line series for other metrics", () => {
    const option = makeLineChart([{ t: 1, value: 3 }], { color: "#4ae3a2", yAxisName: "ms", unit: " ms" });
    const series = option.series as Array<{ type: string; data: unknown[] }>;
    expect(series[0].type).toBe("line");
    expect(series[0].data).toEqual([[1000, 3]]);
    expect(option.xAxis).toMatchObject({ type: "time" });
    const yAxis = option.yAxis as {
      splitNumber: number;
      axisLabel: { formatter: (value: number) => string; hideOverlap: boolean };
    };
    expect(yAxis.splitNumber).toBe(4);
    expect(yAxis.axisLabel.hideOverlap).toBe(true);
    expect(yAxis.axisLabel.formatter(150)).toBe("150");
    expect(yAxis.axisLabel.formatter(0.05)).toBe("0.05");
    expect(yAxis.axisLabel.formatter(150)).not.toContain("ms");
  });

  it("keeps availability to a single column", () => {
    expect(METRICS.find((metric) => metric.key === "availability")?.span2).toBe(false);
  });

  it("formats axis numbers without crowding", () => {
    expect(formatAxisNumber(150)).toBe("150");
    expect(formatAxisNumber(0)).toBe("0");
    expect(formatAxisNumber(0.05)).toBe("0.05");
    expect(formatAxisNumber(12.04)).toBe("12");
    expect(formatAxisNumber(1.26)).toBe("1.3");
  });
});
