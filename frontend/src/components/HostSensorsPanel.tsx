import type { DeviceHostMetrics } from "../api/client";

interface HostSensorsPanelProps {
  metrics: DeviceHostMetrics;
}

function formatValue(value: number | null | undefined): string {
  return value == null ? "—" : `${value.toFixed(1)} °C`;
}

function formatReadAt(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString() : "—";
}

/**
 * Board temperatures read by LibreHardwareMonitor on the Windows host. These
 * never appear over SNMP, so they are shown separately from the device's own
 * environmental sensors.
 */
export function HostSensorsPanel({ metrics }: HostSensorsPanelProps) {
  if (!metrics.available) {
    return null;
  }

  const sensors = metrics.sensors ?? [];

  return (
    <section
      className="host-sensors-panel"
      aria-labelledby="host-sensors-heading"
    >
      <h3 id="host-sensors-heading" className="panel-heading">
        Host sensors
      </h3>
      <p className="not-collected-note muted">
        Read from LibreHardwareMonitor on{" "}
        <span className="mono">{metrics.hostname ?? "this host"}</span>. CPU and
        board sensors are not available over SNMP.
      </p>
      <div className="facts-grid">
        <div className="fact-item">
          <span className="fact-label">CPU temperature</span>
          <span className="fact-value mono">
            {formatValue(metrics.cpu_temperature_celsius)}
          </span>
        </div>
        <div className="fact-item">
          <span className="fact-label">Sensor</span>
          <span className="fact-value mono">
            {[metrics.cpu_sensor, metrics.cpu_hardware]
              .filter(Boolean)
              .join(" · ") || "—"}
          </span>
        </div>
        <div className="fact-item">
          <span className="fact-label">Reader</span>
          <span className="fact-value mono">
            {metrics.reader_ok == null
              ? "Unknown"
              : metrics.reader_ok
                ? "Healthy"
                : "No readings"}
          </span>
        </div>
        <div className="fact-item">
          <span className="fact-label">Last reading</span>
          <span className="fact-value mono">
            {formatReadAt(metrics.last_read_at)}
          </span>
        </div>
      </div>
      {sensors.length > 0 && (
        <ul className="not-collected-list" role="list">
          {sensors.map((sensor) => (
            <li
              key={`${sensor.hardware}:${sensor.sensor}`}
              className="not-collected-item"
            >
              <span className="not-collected-label">
                {sensor.sensor}{" "}
                <span className="muted">· {sensor.hardware}</span>
              </span>
              <span className="not-collected-value mono">
                {sensor.value_celsius.toFixed(1)} °C
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
