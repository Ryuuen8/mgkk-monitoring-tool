import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { MetricGraphTile } from "./MetricGraphTile";
import { METRICS } from "../metrics/registry";

afterEach(cleanup);

const cpu = METRICS.find((metric) => metric.key === "cpu")!;

describe("MetricGraphTile accuracy", () => {
  it("does not display an old sample as current", () => {
    const { container, getByText, getByRole } = render(
      <MetricGraphTile
        metric={cpu}
        data={{
          metric_key: "cpu",
          unit: "%",
          step_seconds: 300,
          range_seconds: 86_400,
          current: 91,
          points: [{ t: 1000, value: 91 }],
          observed_at: "2026-01-01T00:16:40Z",
          stale: true,
        }}
        isLoading={false}
        error={null}
        rangeLabel="24 hours"
      />,
    );

    expect(getByText("Stale data")).toBeTruthy();
    expect(getByRole("img", { name: "CPU: Stale data" })).toBeTruthy();
    expect(container.textContent).not.toContain("91%");
  });
});
