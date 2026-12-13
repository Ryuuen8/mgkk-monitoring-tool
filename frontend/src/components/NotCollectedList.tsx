interface NotCollectedListProps {
  device: {
    temperature_celsius: number | null;
    fans_ok: boolean | null;
    power_supplies_ok: boolean | null;
    voltage_volts: number | null;
  };
  /** When the host exporter reports a CPU temperature for this device, the
   * Temperature row moves to the Host sensors panel instead of appearing here. */
  hostTemperatureCelsius?: number | null;
}

export function NotCollectedList({
  device,
  hostTemperatureCelsius = null,
}: NotCollectedListProps) {
  const notCollectedItems = [
    { key: "Temperature", value: device.temperature_celsius == null ? "—" : `${device.temperature_celsius} °C`, available: device.temperature_celsius != null },
    { key: "Fan health", value: device.fans_ok == null ? "—" : device.fans_ok ? "Normal" : "Alert", available: device.fans_ok != null },
    { key: "Power supplies", value: device.power_supplies_ok == null ? "—" : device.power_supplies_ok ? "Normal" : "Alert", available: device.power_supplies_ok != null },
    { key: "Voltage", value: device.voltage_volts == null ? "—" : `${device.voltage_volts} V`, available: device.voltage_volts != null },
  ].filter(
    (item) =>
      !item.available &&
      !(item.key === "Temperature" && hostTemperatureCelsius != null),
  );

  if (notCollectedItems.length === 0) {
    return null;
  }

  return (
    <section className="not-collected-panel" aria-labelledby="not-collected-heading">
      <h3 id="not-collected-heading" className="panel-heading">
        Not collected
      </h3>
      <p className="not-collected-note muted">
        These readings are not exposed by this device&apos;s monitoring profile.
      </p>
      <ul className="not-collected-list" role="list">
        {notCollectedItems.map((item) => (
          <li key={item.key} className="not-collected-item">
            <span className="not-collected-label">{item.key}</span>
            <span className="not-collected-value mono">{item.value}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
