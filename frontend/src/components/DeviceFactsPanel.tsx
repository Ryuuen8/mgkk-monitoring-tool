import type { DeviceV1 } from "../api/client";

interface DeviceFactsPanelProps {
  device: DeviceV1;
}

export function DeviceFactsPanel({ device }: DeviceFactsPanelProps) {
  const facts = [
    { label: "Collector", value: device.collector.replace("_", " ").replace(/\b\w/g, (l) => l.toUpperCase()) },
    { label: "Vendor / model", value: [device.vendor, device.model].filter(Boolean).join(" · ") || "—" },
    { label: "Serial / software", value: [device.serial_number, device.os_version].filter(Boolean).join(" · ") || "—" },
    { label: "Monitoring profile", value: device.profile ?? (device.basic_metrics_only ? "None (basic metrics only)" : "None") + (device.profile_pinned ? " (pinned)" : "") },
    { label: "Check settings", value: `${device.ping_count} pings / ${device.ping_timeout_seconds}s` },
  ];

  return (
    <section className="device-facts-panel" aria-labelledby="device-facts-heading">
      <h3 id="device-facts-heading" className="panel-heading">
        Device facts
      </h3>
      <div className="facts-grid">
        {facts.map((fact) => (
          <div key={fact.label} className="fact-item">
            <span className="fact-label">{fact.label}</span>
            <span className="fact-value mono">{fact.value}</span>
          </div>
        ))}
      </div>
    </section>
  );
}