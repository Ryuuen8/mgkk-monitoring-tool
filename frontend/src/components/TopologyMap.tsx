import { useQuery } from "@tanstack/react-query";
import cytoscape, { type Core, type ElementDefinition } from "cytoscape";
import type * as CytoscapeType from "cytoscape";
import { useEffect, useMemo, useRef } from "react";
import { api, errorMessage, type Topology } from "../api/client";
import {
  DEFAULT_ICON,
  ICON_BODIES,
  STATUS_ICON_COLOR,
  detectIconType,
  deviceIcon,
} from "./topologyIcons";

type Props = {
  onOpenDevice: (id: string) => void;
};

function nodeStatus(up: boolean | null): string {
  if (up === true) return "up";
  if (up === false) return "down";
  return "unknown";
}

function utilizationStyle(percent: number | null): {
  color: string;
  width: number;
} {
  if (percent === null) return { color: "#3d4a55", width: 1.5 };
  if (percent >= 80) return { color: "#e2726e", width: 5 };
  if (percent >= 50) return { color: "#e0b45c", width: 3.5 };
  return { color: "#68d2ad", width: 2 };
}

function buildElements(data: Topology): ElementDefinition[] {
  const elements: ElementDefinition[] = [];
  const known = new Set(data.nodes.map((node) => node.device_id));

  for (const node of data.nodes) {
    elements.push({
      data: {
        id: node.device_id,
        label: node.name,
        site: node.site,
        status: nodeStatus(node.up),
        type: detectIconType(node.name, node.hostname, node.device_type),
        ghost: false,
      },
    });
  }

  for (const link of data.links) {
    let target = link.target_device_id;
    if (target === null) {
      target = `ghost-${link.id}`;
      elements.push({
        data: {
          id: target,
          label: link.target_name ?? link.target_address ?? "unknown",
          site: link.target_address ?? "",
          status: "ghost",
          ghost: true,
        },
      });
    }
    if (!known.has(link.source_device_id)) continue;

    const utilization = utilizationStyle(link.utilization_percent);
    elements.push({
      data: {
        id: `link-${link.id}`,
        source: link.source_device_id,
        target,
        label:
          link.utilization_percent === null
            ? link.protocol.toUpperCase()
            : `${link.utilization_percent.toFixed(0)}%`,
        color: utilization.color,
        width: utilization.width,
        stale: link.status === "stale",
      },
      classes: link.status === "stale" ? "stale" : "",
    });
  }
  return elements;
}

const STYLE: CytoscapeType.StylesheetJson = [
  {
    selector: "node",
    style: {
      width: 40,
      height: 40,
      "background-color": "transparent",
      "background-image": DEFAULT_ICON,
      "background-fit": "contain",
      "background-width": "100%",
      "background-height": "100%",
      "background-position-x": "50%",
      "background-position-y": "50%",
      "background-opacity": 1,
      "border-width": 0,
      label: "data(label)",
      color: "#e9edf2",
      "font-size": 10,
      "font-family": "DM Sans, sans-serif",
      "text-valign": "bottom",
      "text-margin-y": 6,
      "text-outline-color": "#10151c",
      "text-outline-width": 2,
    },
  },
  ...Object.keys(ICON_BODIES).flatMap((type) =>
    Object.entries(STATUS_ICON_COLOR).map(([status, color]) => ({
      selector: `node[type = "${type}"][status = "${status}"]`,
      style: { "background-image": deviceIcon(type, color) },
    })),
  ),
  {
    selector: 'node[status = "ghost"]',
    style: {
      "background-color": "#151c24",
      "background-image": "none",
      "border-width": 2,
      "border-color": "#4a5763",
      "border-style": "dashed",
      shape: "round-rectangle",
      width: 36,
      height: 26,
      color: "#93a0ac",
    },
  },
  {
    selector: "edge",
    style: {
      width: "data(width)",
      "line-color": "data(color)",
      "target-arrow-color": "data(color)",
      "curve-style": "bezier",
      label: "data(label)",
      "font-size": 8,
      color: "#9aa6b1",
      "text-rotation": "autorotate",
      "text-background-color": "#10151c",
      "text-background-opacity": 0.85,
      "text-background-padding": "2px",
    },
  },
  {
    selector: "edge.stale",
    style: { "line-style": "dashed", opacity: 0.6 },
  },
];

function TopologyMap({ onOpenDevice }: Props) {
  const container = useRef<HTMLDivElement | null>(null);
  const graph = useRef<Core | null>(null);

  const topologyQuery = useQuery<Topology>({
    queryKey: ["v1-topology"],
    queryFn: async () => {
      const response = await api.GET("/api/v1/topology");
      if ("error" in response) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 30_000,
  });

  const data = topologyQuery.data;
  const elements = useMemo(
    () => (data ? buildElements(data) : []),
    [data],
  );

  useEffect(
    () => () => {
      graph.current?.destroy();
      graph.current = null;
    },
    [],
  );

  useEffect(() => {
    if (!container.current) return;
    const instance =
      graph.current ??
      cytoscape({
        container: container.current,
        style: STYLE,
        elements: [],
        wheelSensitivity: 0.2,
      });
    graph.current = instance;
    instance.elements().remove();
    instance.add(elements);
    instance
      .layout({
        name: "cose",
        animate: false,
        padding: 48,
        nodeRepulsion: 12000,
      })
      .run();

    instance.off("tap");
    instance.on("tap", "node", (event) => {
      const node = event.target.data();
      if (!node.ghost) onOpenDevice(node.id as string);
    });
  }, [elements, onOpenDevice]);

  if (topologyQuery.isPending) {
    return <section className="page-section muted">Loading topology…</section>;
  }
  if (topologyQuery.error || !data) {
    return (
      <section className="page-section">
        <p className="banner banner-error">
          Topology unavailable: {errorMessage(topologyQuery.error)}
        </p>
      </section>
    );
  }

  const resolved = data.links.filter((link) => link.target_device_id).length;
  const unresolved = data.links.length - resolved;

  return (
    <section className="page-section">
      <div className="intro">
        <p className="eyebrow">
          TOPOLOGY <span> / </span> MAP
        </p>
        <h1>What is connected, and how busy.</h1>
        <p className="subtitle">
          {data.nodes.length} device{data.nodes.length === 1 ? "" : "s"} ·{" "}
          {resolved} resolved link{resolved === 1 ? "" : "s"} · {unresolved}{" "}
          unresolved · updated{" "}
          {new Date(data.generated_at).toLocaleTimeString()}
        </p>
      </div>

      {!data.metrics_available && (
        <p className="banner banner-warning">
          Prometheus is unreachable. Status colours and link utilization are
          hidden until it recovers; the stored map is still shown.
        </p>
      )}

      <div className="topology-legend">
        <span className="legend-item">
          <span className="legend-dot legend-up" /> Up
        </span>
        <span className="legend-item">
          <span className="legend-dot legend-down" /> Down
        </span>
        <span className="legend-item">
          <span className="legend-dot legend-unknown" /> Unknown
        </span>
        <span className="legend-item">
          <span className="legend-dot legend-ghost" /> Unresolved neighbour
        </span>
        <span className="legend-item">
          <span className="legend-line legend-low" /> &lt;50%
        </span>
        <span className="legend-item">
          <span className="legend-line legend-mid" /> 50–80%
        </span>
        <span className="legend-item">
          <span className="legend-line legend-high" /> ≥80%
        </span>
      </div>

      {data.nodes.length === 0 ? (
        <p className="empty-state">
          No active devices yet. Collect neighbours or add devices first.
        </p>
      ) : (
        <div
          aria-label="Network topology map"
          className="topology-canvas"
          ref={container}
        />
      )}

      <p className="muted topology-hint">
        Select a device to open it. Dashed links were not seen in the last
        collection cycle.
      </p>
    </section>
  );
}

export default TopologyMap;
