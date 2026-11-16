# Phase 2 telemetry verification

This procedure compares the app's rates with the cumulative counters exposed
by the lab `snmpd` target, MikroTik CHR, and Cisco IOS-XE device. It is a manual
integration check; the automated tests use mocked SNMP, RouterOS, and
RESTCONF responses. No live-device comparison is implied until these steps
have been run in the target lab.

## Prepare

1. Start the optional lab using [lab-setup.md](./lab-setup.md), apply database
   migrations, and configure one Generic SNMP device for the Linux `snmp-lab`
   agent, one MikroTik device for the CHR, and optionally a Cisco IOS-XE
   device for the Cisco checks.
2. Use a SNMP profile and a RouterOS profile created in the app. Do not put
   real or production credentials in shell history or terminal transcripts.
3. Ensure both devices have completed at least two polls. Select their
   interfaces in Device Detail, and wait at least five minutes for a complete
   rate window. The UI displays the last collected values and offers 24-hour,
   7-day, and 30-day history.

## Linux `snmpd` counter comparison

Run Net-SNMP's `snmpwalk`/`snmpget` on a trusted machine that can reach the lab
network. Obtain the `snmp-lab` container IP from Docker, then use the lab-only
v2c community value and numeric OIDs. Compose's `--env-file` does not export
variables into the current PowerShell session, so set
`LAB_SNMP_V2C_COMMUNITY` from the private local lab config without echoing or
recording the value in shared logs:

```powershell
docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' `
  (docker compose --env-file .env.lab -f compose.yaml -f deploy/docker-compose.lab.yml ps -q snmp-lab)
snmpwalk -v2c -c $env:LAB_SNMP_V2C_COMMUNITY -On <snmp-lab-ip> 1.3.6.1.2.1.2.2.1.2
snmpget -v2c -c $env:LAB_SNMP_V2C_COMMUNITY -On <snmp-lab-ip> `
  1.3.6.1.2.1.31.1.1.1.6.<ifIndex> 1.3.6.1.2.1.31.1.1.1.10.<ifIndex>
```

The walk maps interface descriptions to `ifIndex`; the GET returns inbound
and outbound 64-bit octet counters. Capture both values twice over the same
five-minute interval and calculate each direction as:

```text
Mbps = (counter_at_end - counter_at_start) * 8 / elapsed_seconds / 1,000,000
```

Compare this result with the UI's current in/out Mbps for the same interface,
and with Grafana's `rate(interface_in_bytes_total[5m]) * 8` and
`rate(interface_out_bytes_total[5m]) * 8` series. Poll timing and the
five-minute moving rate can cause small differences; verify the values trend
together over several intervals. The lab SNMP view includes IF-MIB, EtherLike,
HOST-RESOURCES, and ENTITY-SENSOR OIDs under the MIB-2 subtree.

## MikroTik CHR comparison

In the CHR terminal (or the WinBox Terminal), select the interface being
viewed and run:

```routeros
/interface monitor-traffic ether1 once
/interface print stats where name="ether1"
```

`monitor-traffic` reports an instantaneous rx/tx bit rate. The interface
statistics expose cumulative byte counters. For a like-for-like check, record
the cumulative rx/tx byte counters, wait five minutes, record them again, and
apply the same Mbps formula above. Compare those averages with the UI and the
Grafana 5-minute counter rates. Use `monitor-traffic` as an immediate
sanity-check that the direction and approximate rate agree. If a virtual,
bridge, VLAN, or tunnel interface advertises an incorrect speed, set its
manual speed override in Device Detail; utilization is rate divided by that
effective speed in bits per second.

## Cisco IOS-XE comparison

Use the Cisco lab device from [lab-setup.md](./lab-setup.md), or any IOS-XE
device with SNMP and, optionally, RESTCONF enabled. Confirm that the device
collects with the Cisco collector and SNMP profile, and that at least two polls
have completed.

On the device, compare the app's health values with:

```text
show processes cpu | include CPU utilization
show memory statistics
show environment all
show interfaces counters errors
show interfaces <interface> | include CRC|input errors|output errors|discards
```

The collector prefers CISCO-PROCESS-MIB `cpmCPUTotal5minRev`
(`1.3.6.1.4.1.9.9.109.1.1.1.1.8.<cpuIndex>`) over the 1-minute and 5-second
columns, and averages all reported CPU table rows (for example stack members).
Memory comes from CISCO-MEMORY-POOL-MIB used/free columns
(`1.3.6.1.4.1.9.9.48.1.1.1.5` and `.6`). Temperature, voltage, fan, and
power-supply state come from CISCO-ENVMON-MIB; compare them with
`show environment all`. Interface CRC/FCS counters come from the same
EtherLike-MIB walk used by the generic collector and should track
`show interfaces counters errors` over several intervals.

For a RESTCONF check type, compare the app with:

```text
GET /restconf/data/Cisco-IOS-XE-process-cpu-oper:cpu-usage/cpu-utilization
GET /restconf/data/Cisco-IOS-XE-interfaces-oper:interfaces/interface
GET /restconf/data/ietf-interfaces:interfaces-state
```

The collector reads the Cisco interfaces-oper model first and falls back to
`ietf-interfaces:interfaces-state` when the Cisco model is unavailable. CPU
uses the five-minute leaf when the device exposes it. Interface counters and
rates appear as `interface_*` metrics with the same labels as SNMP devices.

## Cisco OID and SSH verification

`docs/cisco-oid-table.md` lists every Cisco OID the profiles use, the profile
file and metric key it feeds, and whether a row is covered by a replay fixture.
None of those rows has been confirmed against a real device or a real captured
walk yet: `tests/fixtures/walks/cisco-iosxe.snmprec` is a hand-built sample of
the expected schema, not a recording. When a lab IOS-XE device is available,
confirm each row with:

```text
snmpwalk -v2c -c <lab-community> -On <device> 1.3.6.1.4.1.9.9.109.1.1.1.1.8
snmpwalk -v2c -c <lab-community> -On <device> 1.3.6.1.4.1.9.9.48.1.1.1.5
snmpwalk -v2c -c <lab-community> -On <device> 1.3.6.1.4.1.9.9.48.1.1.1.6
snmpwalk -v2c -c <lab-community> -On <device> 1.3.6.1.4.1.9.9.13.1.3
snmpwalk -v2c -c <lab-community> -On <device> 1.3.6.1.4.1.9.9.13.1.4
snmpwalk -v2c -c <lab-community> -On <device> 1.3.6.1.4.1.9.9.13.1.5
snmpwalk -v2c -c <lab-community> -On <device> 1.3.6.1.4.1.9.9.117.1.1.2
snmpwalk -v2c -c <lab-community> -On <device> 1.3.6.1.4.1.9.9.500.1.2.1
snmpwalk -v2c -c <lab-community> -On <device> 1.3.6.1.2.1.10.7.2.1.3
```

Empty output for a subtree means the platform does not implement that MIB;
record the gap instead of treating it as a collector bug. Capture the actual
walk (for example with `snmprec` output from `snmpsim-record` or
`snmpwalk -Oqn`) and commit it as a fixture before changing profile OIDs.

Optional SSH collection is disabled by default and must stay read-only on the
device account. To check it, enable it in the device profile, set
`ssh_credential_profile_id` on the device, and confirm that only allowlisted
`show`/`display` commands from the profile run (the collector rejects other
commands and shell metacharacters). The parsed output lands as the `ssh` and
`ssh_inventory` snapshots in the device detail API response; confirm the
hostname, model, serial number, and version match the device. Concurrent SSH
sessions are capped per device by the profile's `max_sessions` (1 by default)
and globally at four.

## API and dashboard spot checks

The interface history endpoints accept only 24-hour, 7-day, and 30-day ranges:

```text
GET /api/v1/devices/{device_uuid}/interfaces/summary
GET /api/v1/devices/{device_uuid}/bandwidth?range_hours=24&step_seconds=300
GET /api/v1/devices/{device_uuid}/bandwidth?range_hours=168&step_seconds=1800
GET /api/v1/devices/{device_uuid}/bandwidth?range_hours=720&step_seconds=3600
GET /api/v1/devices/{device_uuid}/interfaces/{interface_id}/metrics?range_hours=24&step_seconds=300
PATCH /api/v1/devices/{device_uuid}/interfaces/{interface_id}   {"speed_override_bps": 1000000000}
PATCH /api/v1/devices/{device_uuid}/interfaces/{interface_id}   {"speed_override_bps": null}
```

`/interfaces/summary` returns the current in/out rate and utilization for every
interface of one device. `/bandwidth` aggregates every interface into one
in/out series plus current and peak values; the per-link endpoint adds the
same `summary` block to its history, and a `null` override clears a manual
speed. A zero or negative override returns 422.

In Prometheus, query `interface_in_octets_total`, `interface_out_octets_total`,
`interface_in_bits_per_second`, `interface_out_bits_per_second`,
`interface_in_utilization_ratio`, `interface_out_utilization_ratio`, and
`rate(interface_in_crc_errors_total[5m])`. Confirm every interface time series
uses only `device`, `interface`, and `site` labels. Device-level series such as
`snmp_up`, `device_uptime_seconds`, `device_cpu_usage_percent`,
`device_memory_used_bytes`, `device_memory_total_bytes`,
`device_temperature_celsius`, `device_fan_status`,
`device_power_supply_status`, `device_power_supplies_total`,
`device_power_supplies_failed`, `device_power_redundancy_status`,
`device_stack_members_total`, `device_stack_ready`, and
`device_stack_roles_ok` use only `device` and `site`. Operational snapshots
(DHCP leases, ARP entries, wireless summaries, and SSH output) are PostgreSQL
data and must not appear as Prometheus labels.

The recording rules live in `deploy/prometheus/rules/telemetry.yml` and are
mounted into Prometheus by `compose.yaml`. `interface_*_bits_per_second` is
`rate(..._octets_total[5m]) * 8`;
`interface_*_utilization_ratio` is that rate divided by `interface_speed_bps`
and is only emitted when the speed is known and non-zero. Rates are never
computed in Python.

Grafana provisions **Router Health** (`mgkk-router-health`) and **Switch
Health** (`mgkk-switch-health`) from `deploy/grafana/dashboards/`, next to the
existing Generic, MikroTik, and Cisco dashboards. Router Health shows
availability, CPU, memory, aggregate in/out Mbps, interface utilization,
packet loss, errors and discards, and temperature. Switch Health shows
ports up/total, an admin/oper status table, per-port traffic and utilization,
errors, CRC/FCS errors, discards, port speed, and fan/PSU/temperature health.
Confirm each panel matches the device page summary tiles and the device's own
counters over the same range and interface selection.

In the UI, open a device and check that:

1. The summary tiles show availability, CPU, memory, aggregate in/out, interface
   utilization, packet loss, errors/discards, and temperature (or the switch
   equivalents: ports up, peak port utilization, errors, CRC, discards, port
   speed, hardware health, temperature).
2. **Device bandwidth** switches between 24 hours, 7 days, and 30 days and
   shows current and peak in/out rates.
3. **Interfaces** lists admin and operational status, effective speed, current
   in/out rate, utilization, and errors/CRC/discards; selecting a link draws its
   traffic, utilization, and error charts for the same range.
4. A device with no matching profile shows the **basic metrics only** banner and
   `None (basic metrics only)` under Monitoring profile; the **Coverage** tab
   lists it under "Needs a profile".

Run the automated checks with:

```text
uv run pytest tests/test_v1_api.py tests/test_metrics_api.py tests/test_grafana_dashboards.py
cd frontend && npm test && npm run build
cd frontend && E2E_BASE_URL=http://localhost:5173 E2E_DEVICE_IP=<lab-device-ip> npx playwright test
```

The Playwright test skips itself unless `E2E_BASE_URL` and `E2E_DEVICE_IP` are
set; it needs at least one SNMP credential profile and leaves the added device
in the inventory for manual cleanup.

