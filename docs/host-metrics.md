# Host CPU temperature (optional, Windows)

The stack can chart the temperature of the Windows PC that runs Docker Desktop,
next to the router and switch telemetry. This is an optional add-on: Docker
containers cannot read motherboard sensors, and Windows has no built-in CPU
temperature API, so a small exporter runs on the host and reads
[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)'s
web server.

Flow:

```
CPU / board sensors
  └─ LibreHardwareMonitor (Windows app, must run elevated)
       └─ web server  http://127.0.0.1:8085/data.json
            └─ deploy/host-metrics/lhm_exporter.py  (Windows host, port 9877)
                 └─ Prometheus scrape via host.docker.internal:9877
                      ├─ Grafana "Host Health" dashboard + alert rules
                      └─ API "Host sensors" panel on the matching device page
```

> LibreHardwareMonitor removed its WMI provider in version 0.9.5, so the
> `root\LibreHardwareMonitor` namespace no longer exists. This exporter uses the
> web server instead and works with 0.9.5 and newer.

## Requirements

- Windows 10/11 desktop or laptop with a CPU/board sensor that
  LibreHardwareMonitor supports (most Intel and AMD boards; virtual machines
  have no sensors).
- LibreHardwareMonitor 0.9.5 or newer, running as administrator.
- Administrator rights to install the firewall rule and the scheduled task.
- The Compose stack running from this repository (`docker compose up -d`).

## Setup

### 1. Configure LibreHardwareMonitor

1. Start LibreHardwareMonitor **as administrator** (right-click > Run as
   administrator). Without elevation it cannot read the SuperIO/CPU sensors.
2. Open **Options > Remote Web Server** and tick **Run**. The default listener
   is port 8085; leave it unless it collides with something else.
3. In **Options**, enable **Start with Windows**, **Start minimized**, and
   **Minimize on close**, so it keeps running after login. While
   LibreHardwareMonitor is elevated, **Start with Windows** registers a
   scheduled task named `LibreHardwareMonitor` that runs it with the highest
   privileges, so it starts without a UAC prompt. (The exporter itself is a
   separate logon task, installed in step 4.)
4. Confirm the main window lists a CPU temperature (for AMD: `Core
   (Tctl/Tdie)`, for Intel: `CPU Package`).

### 2. Verify the web server

In PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:8085/data.json | ConvertTo-Json -Depth 3 |
    Select-String "Temperature|Core|Package"
```

Or open <http://127.0.0.1:8085/> in a browser. If neither answers, the web
server is not enabled; repeat step 1.2.

### 3. Verify the exporter

From the repository root:

```powershell
.\.venv\Scripts\python.exe deploy\host-metrics\lhm_exporter.py --once
```

The JSON output shows every temperature sensor and the selected
`cpu_temperature`. If it reports that the web server is unreachable, go back to
step 1.2.

### 4. Install the background task and firewall rules

In an **elevated** PowerShell window:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\host-metrics\install.ps1
```

This registers the logon task `MGKK Host Temperature Exporter`, starts it,
allows inbound TCP 9877 from the private ranges Docker Desktop uses
(`172.16.0.0/12` and `192.168.0.0/16`), and blocks inbound TCP 8085 so the
unauthenticated LibreHardwareMonitor UI is not exposed to the LAN. Loopback
traffic is not filtered, so the exporter still reaches the UI. To remove
everything later:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\host-metrics\install.ps1 -Remove
```

The firewall rule is deliberately scoped to private Docker/WSL ranges. If your
`vEthernet (WSL)` adapter uses a different range, tighten or widen the rule to
match:

```powershell
Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object InterfaceAlias -like '*WSL*' |
    Select-Object InterfaceAlias, IPAddress, PrefixLength
```

The exporter only reads sensors; it never writes to the system. Its own
endpoint has no authentication, which is why the firewall must stay scoped to
the local Docker networks.

### 5. Restart Prometheus and verify

`deploy/prometheus.yml` already contains the `host` scrape job, and
`compose.yaml` gives Prometheus a dedicated bridge plus a
`host.docker.internal` entry. Apply the Compose change:

```powershell
docker compose up -d prometheus
```

Verify the scrape path from inside the container:

```powershell
docker compose exec prometheus wget -qO- http://host.docker.internal:9877/metrics
```

Then query Prometheus:

```powershell
docker compose exec prometheus wget -qO- "http://localhost:9090/api/v1/query?query=host_cpu_temperature_celsius"
```

The response should contain a value with `"status":"success"`. The Prometheus
UI also shows the `host` target as `UP` (reach it through an SSH tunnel or the
Grafana Explore view).

### 6. Open the dashboard

In Grafana, open **Dashboards > MGKK Monitoring > Host Health**. It shows the
current CPU temperature, its history, every temperature sensor, and whether the
exporter and sensor reader are healthy.

### 7. Show host temperatures on the device page

The exporter also publishes `host_info{hostname,ip}`. The API matches it to a
device when one of the addresses equals the device's management IP, or the
hostname equals the device name or its SNMP system name. On a match the device
page (PC12 in the lab) adds a **Host CPU temperature** graph to the metric grid
and a **Host sensors** panel with the current CPU temperature, the sensor name,
reader health, and every board temperature. The graph follows the page's range
selector (1 hour to 30 days). The duplicate "Temperature" row then disappears
from **Not collected**.

`GET /api/v1/devices/{device_id}/host-metrics` returns `{"available": false}`
when Prometheus is down or when no host matches, so unrelated network gear is
unaffected. If the panel does not appear, confirm the identity series and that
the device name, SNMP system name, or management IP matches:

```powershell
docker compose exec prometheus wget -qO- "http://localhost:9090/api/v1/query?query=host_info"
```

The hostname is the Windows computer name (`MGKKPC-01` here); a device polled
over SNMP usually reports the same value as its system name (`sysName`).

## Metrics

| Metric | Labels | Meaning |
|---|---|---|
| `host_cpu_temperature_celsius` | `hostname`, `hardware`, `sensor` | Best aggregate CPU temperature |
| `host_temperature_celsius` | `hostname`, `hardware`, `sensor` | Every plausible temperature sensor |
| `host_hardware_reader_ok` | `hostname` | 1 when the last sensor read succeeded |
| `host_hardware_last_read_timestamp_seconds` | `hostname` | Unix time of the last successful read |
| `host_info` | `hostname`, `ip` | Identity series (one per local IPv4 address) used to match a device |

Sensors with no value, a value of 0 (LibreHardwareMonitor uses it for
unsupported sensors), or an implausible value are skipped.

## Alerts

`deploy/prometheus/alerts.yml` adds a `mgkk-host` group:

- `HostCPUTemperatureHigh` - CPU temperature above 85 C for 5 minutes.
- `HostHardwareSensorsUnreadable` - the exporter is up but cannot read
  LibreHardwareMonitor for 5 minutes.

Adjust the threshold in `alerts.yml` to match the CPU (AMD Ryzen desktop parts
typically throttle near 95 C). The rules stay silent when the `host` job is
absent, so they do not fire on deployments that never install the exporter.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `--once` says the web server is not reachable | LibreHardwareMonitor is not running, not elevated, or **Options > Remote Web Server > Run** is not ticked. |
| Web server answers but `--once` returns no sensors | Update LibreHardwareMonitor; check that its window shows temperatures. Some boards expose no readable SuperIO sensor. |
| After a reboot `host_hardware_reader_ok` is 0 | LibreHardwareMonitor did not start. Tick **Options > Start with Windows** while it runs elevated, or start it manually; the exporter recovers on its next 5-second poll. |
| Prometheus target `host` is DOWN | Exporter not running, port mismatch, or the firewall rule is missing. Run `Invoke-WebRequest http://127.0.0.1:9877/metrics` on the host, then the `docker compose exec` check above. |
| Exporter log says port 9877 is in use | Another process uses 9877; pass `--port` to the exporter and update the `host` target in `deploy/prometheus.yml`. |
| Container cannot resolve `host.docker.internal` | The Compose file already adds it to Prometheus; re-run `docker compose up -d prometheus` after pulling the change. |
| Dashboard panels are empty | Run the Prometheus query above; if it returns no series, inspect the Grafana time range and the `instance` variable. |
| Temperature looks stuck or wrong | Restart LibreHardwareMonitor and confirm its own window shows the same value; update the application. |

## Non-Windows deployments

The scrape job and alerts are harmless on Linux: the target simply stays DOWN
until an exporter exists. To keep the target list clean, remove the `host` job
from `deploy/prometheus.yml` and skip the dashboard.
