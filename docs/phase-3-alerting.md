# Phase 3: Alerting, Syslog, and Live Updates

This phase connects four event sources — Prometheus alerts, Alertmanager
webhooks, device syslog, and SNMP traps — to PostgreSQL, Redis, the WebSocket
API, and the React UI. It works the same way for `generic_snmp`, `mikrotik`,
and `cisco` devices because alert rules and live events use collector-neutral
labels.

## End-to-end flow

```mermaid
flowchart LR
    Targets[Devices] -->|ICMP / SNMP / RESTCONF / RouterOS| Worker[Poller worker]
    Worker -->|metrics| Prom[Prometheus]
    Prom -->|alert rules| AM[Alertmanager]
    AM -->|webhook /api/v1/alerts/webhook| API[FastAPI]
    AM -->|email / Telegram| Ops[On-call channels]
    Targets -->|UDP/TCP 5514| Syslog[Syslog receiver]
    Targets -->|SNMP traps UDP 162| Traps[SNMP trap listener]
    Syslog -->|POST /api/v2/alerts| AM
    Traps -->|POST /api/v2/alerts| AM
    Worker -->|device_status / interface_status| Redis[(Redis Pub/Sub)]
    API -->|alert_fired / alert_resolved| Redis
    Syslog -->|syslog_event| Redis
    Redis -->|/api/v1/ws/events| UI[React UI]
    API --> DB[(PostgreSQL)]
    Syslog --> DB
```

## Alert rules

`deploy/prometheus/alerts.yml` defines five rule groups. Every rule aggregates
with `max by (device, site)` — or `max by (device, interface, site)` for
interfaces — before joining `device_parent_info`, so emitted alerts carry only
low-cardinality labels: `device`, `site`, `severity`, plus `device_id`,
`parent_device`, and `parent_device_id` from the info gauge.

| Group | Alert | Condition (summary) | For | Severity |
|---|---|---|---|---|
| `mgkk-reachability` | `DeviceDown` | `device_up == 0` | 1m | critical |
| | `HighLatency` | mean latency > profile `latency_ms` (default 150) | 5m | warning |
| | `HighPacketLoss` | packet loss > profile `packet_loss_percent` (default 5%) | 5m | warning |
| `mgkk-interfaces` | `InterfaceDown` | admin up, oper down | 2m | warning |
| | `RisingInterfaceErrors` | interface in/out errors increased in 5m | 5m | warning |
| | `CRCFcsErrors` | input CRC/FCS errors increased in 5m | 5m | warning |
| `mgkk-bandwidth` | `HighUtilization` | in or out utilization > profile `utilization_ratio` (default 80%) | 10m | warning |
| | `TrafficDrop` | 5m bit rate < 5% of the 30m average and baseline > 1 Mbit/s | 10m | warning |
| `mgkk-health` | `HighCpu` / `HighMemory` | CPU > 85% / memory > 90% | 10m | warning |
| | `HighTemperature` | temperature > profile limit (default 70 °C) | 5m | critical |
| | `FanFailure` / `PowerSupplyFailure` | fan or PSU state == 0 | 2m | critical |
| | `PSULostRedundancy` | failed > 0 while total ≥ 2 | 5m | warning |
| `mgkk-stack` | `StackMemberLoss` | stack member count fell in 10m | 2m | critical |
| | `StackMasterChange` | stack master ID changed in 10m | none | critical |

`TrafficDrop` compares the current 5-minute rate with the 30-minute average. A
NaN result means "no sample" and does not fire. `StackMasterChange` has no
`for:` because `changes()` already spans ten minutes.

`DeviceDown` uses a 1-minute threshold so the three-minute notification goal
survives the default 60-second poll interval plus Prometheus scrape and the
critical `group_wait: 10s`.

## Profile thresholds

The worker exports one threshold gauge per device and threshold:

```text
device_threshold_latency_ms{device="edge-1", site="HQ"} 150
device_threshold_utilization_ratio{device="core-1", site="HQ"} 0.8
```

Profiles ship defaults and can override any of `latency_ms`,
`packet_loss_percent`, `cpu_percent`, `memory_percent`,
`temperature_celsius`, `utilization_ratio`, and `traffic_drop_ratio`. The
loader fills omitted values from the parent profile and the built-in defaults
in `backend/app/profiles/schema.py`. Rules join these gauges with
`on (device, site) group_left` so the `interface` label survives. The global
rules apply to every device; a profile changes the limits, not the rule set.

## Parent inhibition

The worker exports one info series per device:

```text
device_parent_info{
  device="edge-1", site="HQ", device_id="<uuid>",
  parent_device="core-1", parent_device_id="<parent uuid>"
} 1
```

Child devices carry their upstream device's UUID in `parent_device_id`; root
devices leave both parent labels empty. The Prometheus alerting configuration
copies `DeviceDown`'s own `device_id` into `parent_device_id`, so a parent-down
alert has `parent_device_id == <its own uuid>` while downstream alerts have the
same value from inventory:

```yaml
alert_relabel_configs:
  - source_labels: [alertname, device_id]
    regex: 'DeviceDown;(.+)'
    target_label: parent_device_id
    replacement: '$1'
```

Alertmanager then suppresses downstream alerts with
`inhibit_rules equal: ['parent_device_id']`. A second rule suppresses
same-device `InterfaceDown`, `HighLatency`, `HighPacketLoss`, `HighCpu`,
`HighMemory`, `HighTemperature`, `StackMemberLoss`, and `StackMasterChange`
while `DeviceDown` is active, and `PowerSupplyFailure` suppresses
`PSULostRedundancy`. No high-cardinality or topology labels are stored in
Prometheus.

## Alertmanager configuration

`deploy/alertmanager/alertmanager.yml` is a template. Alertmanager has no
environment-expansion flag, so `deploy/alertmanager/entrypoint.sh` renders
`${VAR}` placeholders into `/tmp/alertmanager.yml` from the container
environment before starting Alertmanager. Variables come from `.env`:

| Variable | Purpose |
|---|---|
| `SMTP_SMARTHOST` | Mail relay host:port |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | SMTP authentication (optional) |
| `SMTP_REQUIRE_TLS` | Require STARTTLS for the SMTP relay |
| `ALERT_EMAIL_FROM` / `ALERT_EMAIL_TO` | Sender and recipients |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Telegram chat notifications |
| `ALERT_WEBHOOK_URL` | API ingest URL (`http://api:8000/api/v1/alerts/webhook`) |

Routing groups by `alertname`, `device`, `site`, and `severity` with
`group_wait: 30s`, `group_interval: 5m`, and `repeat_interval: 4h`. All alerts
go to email and the API webhook; critical alerts also go to Telegram through a
faster route (`group_wait: 10s`, `group_interval: 2m`,
`repeat_interval: 1h`). The `Watchdog` alert is routed to `null` so the
always-firing synthetic alert does not page anyone. Both receivers have
`send_resolved: true`.

Create a bot with @BotFather, send it a message, then obtain the chat ID (for
example from `https://api.telegram.org/bot<TOKEN>/getUpdates`) and put both
values in `.env`. The bot token is a secret: keep it out of git and logs.

Validate the configuration after editing:

```powershell
docker compose exec alertmanager amtool check-config /tmp/alertmanager.yml
docker compose exec prometheus promtool check rules /etc/prometheus/alerts.yml
docker run --rm -v "$(pwd -W):/work" -w /work --entrypoint promtool prom/prometheus:v3.5.0 test rules tests/promtool/alerts_test.yml
```

`amtool` checks the rendered file, so start the container first and update
`.env` before recreating Alertmanager when credentials change. CI runs the same
`promtool check rules`, `promtool test rules`, and `amtool check-config` steps.

## Alert storage and API

Alertmanager posts standard Alertmanager v4 webhooks to
`POST /api/v1/alerts/webhook`. Each alert is stored in `alert_events` keyed by
the Alertmanager fingerprint. A resolved notification updates the latest row
for that fingerprint instead of creating a new one. `maintenance_windows` stores
the scope and Alertmanager silence IDs, and `syslog_events` retains critical
syslog messages.

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/alerts/webhook` | Alertmanager webhook (`processed`, `suppressed`) |
| `GET` | `/api/v1/alerts` | Filter by `status`, `severity`, `site`, `device_id`, `acknowledged`; paginated |
| `POST` | `/api/v1/alerts/{alert_id}/ack` | Acknowledge with optional `acknowledged_by` |
| `GET` / `POST` | `/api/v1/maintenance-windows` | List (`active_only`) and create windows |
| `PATCH` / `DELETE` | `/api/v1/maintenance-windows/{window_id}` | Update (re-creates silences) or delete (expires silences) |
| `GET` / `POST` | `/api/v1/silences` | List or create an Alertmanager silence directly |
| `DELETE` | `/api/v1/silences/{silence_id}` | Expire a silence |
| `GET` | `/api/v1/syslog` | Filter by `device_id`, `event_type`, and `min_severity` |
| `WS` | `/api/v1/ws/events` | Live events with optional `site` / `device` scoping |

Alerts inside an open maintenance window with
`suppress_notifications = true` are stored with `suppressed = true` and are not
broadcast, even if Alertmanager is temporarily unreachable. The API also drops
suppression when the matching window is a group window and the device is a
member, or a site window matching the device's site.

## Maintenance windows and silences

Create a window from the UI **Alerts → Maintenance** tab or with:

```json
POST /api/v1/maintenance-windows
{
  "name": "Core switch upgrade",
  "scope_type": "device",
  "target_id": "0f4c4fd8-...",
  "starts_at": "2026-11-14T22:00:00Z",
  "ends_at": "2026-11-15T00:00:00Z",
  "suppress_notifications": true,
  "created_by": "netops"
}
```

Silence matchers are derived from the scope: the device name for device scope,
the site code for site scope, and one silence per group member for group scope.
Silence creation and expiry are best-effort; an unreachable Alertmanager logs a
warning but does not fail the request. Silence IDs are stored comma-separated
in `maintenance_windows.silence_ids`. Updating times or suppression expires the
old silences and creates new ones; deleting the window expires all of them.

The **Alerts → Silences** tab lists Alertmanager silences and can end one
immediately. Each firing alert also has a **Silence** shortcut that pre-fills
matchers for `alertname`, `device`, and `site`; choose 1, 4, 8, 24, or 72
hours and an optional comment. Direct silences are independent of maintenance
windows, so they are not removed when a window ends.

## Syslog receiver

`backend/syslog` runs as the `syslog` Compose service and listens on
**UDP and TCP 5514** (`SYSLOG_PORT`). Messages are parsed, matched to a device
by `mgmt_ip` (falling back to the device name or hostname), stored when
important, and published to Redis.

- Default `SYSLOG_MIN_SEVERITY=5` keeps severity 0–5 (emerg through notice).
- Link down/up, interface state, authentication success/failure, configuration
  changes, BGP changes, DHCP, PPP, Cisco stack member/master changes, fan and
  power-supply state, and power redundancy are classified.
- Link-down, authentication failure, BGP changes, configuration changes, stack,
  fan, and power events are always stored regardless of severity.
- RFC 3164, RFC 5424, MikroTik RouterOS (`interface,info ...`), and Cisco
  mnemonic formats (`%LINK-3-UPDOWN`, `%LINEPROTO-5-UPDOWN`, `%SYS-5-CONFIG_I`,
  `%BGP-5-ADJCHANGE`, `%PLATFORM_STACKWISE-*`, `%PLATFORM_ENV-*`) are supported.

Classified critical events are also posted to Alertmanager, so they follow the
same routing, Telegram/email delivery, inhibition, and silencing as Prometheus
alerts:

| Syslog event | Alertmanager alert | Notes |
|---|---|---|
| Link down / link up | `SyslogLinkDown` | Link up sends a resolved alert |
| Stack member lost / added | `SyslogStackMemberLoss` | Member added sends a resolved alert |
| Stack master change | `SyslogStackMasterChange` | Active for 5 minutes |
| Fan failure / restore | `SyslogFanFailure` | Restore sends a resolved alert |
| PSU failure / restore | `SyslogPowerSupplyFailure` | Restore sends a resolved alert |
| Power redundancy lost / restored | `SyslogPowerRedundancyLost` | Restore sends a resolved alert |

These alerts carry `source="syslog"` plus `device_id`, `site`, and
`parent_device_id`, so parent-down inhibition applies to them too. Delivery is
best-effort: an unreachable Alertmanager is logged and does not drop the stored
event.

MikroTik example (replace the collector address):

```text
/system logging action add name=mgkk target=remote remote=192.0.2.20 remote-port=5514
/system logging add topics=interface,info action=mgkk
/system logging add topics=system,error,critical action=mgkk
```

Cisco IOS/IOS-XE example:

```text
logging host 192.0.2.20 transport udp port 5514
logging trap notifications
service timestamps log datetime msec
```

The receiver is intentionally unauthenticated, like most syslog deployments.
Expose port 5514 only to the device management network.

## SNMP trap listener

`backend/app/traps` is a minimal v2c listener for instant interface, stack, and
power events. It runs as the lab-only `traps` service on **UDP 162**
(`TRAP_PORT`, `TRAP_SNMP_COMMUNITY`) and posts alertmanager alerts with
`source="snmp_trap"`.

- Decodes IF-MIB `linkDown` / `linkUp` traps (`1.3.6.1.6.3.1.1.5.3` and
  `.5.4`), resolving the interface from `ifDescr` and falling back to
  `ifIndex N`. `linkUp` resolves `TrapLinkDown`.
- Classifies Cisco stack traps under `1.3.6.1.4.1.9.9.719` or
  `1.3.6.1.4.1.9.9.500` and power/PSU traps under `1.3.6.1.4.1.9.9.13` as
  `TrapStackChange` and `TrapPowerChange`, each active for 5 minutes.
- Matches the source IP to `devices.mgmt_ip` and adds `device_id`, `site`, and
  `parent_device_id` so inhibition and routing work like every other alert.
- Does not write traps to PostgreSQL; the Alertmanager webhook stores them in
  `alert_events`.

This is intentionally not the full receiver planned for Phase 7. It supports
v2c only: v3 traps carry an engine ID and authentication state that belong with
the complete receiver, and production devices use v3 authPriv. Exact Cisco
stack and power varbind semantics must be confirmed against the lab device; the
listener currently alerts on the enterprise OID prefix and keeps the raw
varbinds in the description.

Cisco IOS-XE lab configuration (rendered by
`backend/scripts/render_cisco_lab_config.py`):

```text
snmp-server enable traps snmp linkdown linkup
snmp-server host 172.31.50.2 version 2c <lab-trap-community>
logging trap notifications
logging host 172.31.50.3 transport udp port 5514
```

## Live events and WebSocket

The worker publishes `device_status` and `interface_status` only on transitions;
the syslog receiver publishes `syslog_event`; the alert webhook publishes
`alert_fired` and `alert_resolved`. All events go to the Redis channel
`mgkk:events` and are broadcast by `GET /api/v1/ws/events`.

- Send the Keycloak access token as the second WebSocket subprotocol:
  `new WebSocket(url, ["bearer", accessToken])`. The server rejects missing or
  invalid tokens with close code 4401 and accounts without a viewer role with
  4403. Query-string tokens are intentionally unsupported so proxy logs do not
  capture credentials.
- `?site=HQ` and `?device=<name-or-uuid>` narrow the stream.
- The server sends a heartbeat every 25 seconds; the React hook reconnects with
  exponential backoff.

The React client uses the stream to update status badges in **Devices** and
**Device Detail** immediately, and invalidates alert/syslog queries in the
**Alerts** tab. The status endpoints still refresh every 10 seconds as a
fallback.

## Verification

Backend and frontend checks:

```powershell
uv run pytest
uv run ruff check backend/app backend/scripts tests
uv run mypy backend/app
Set-Location frontend
npm run lint
npm run test
npm run build
```

Rule and Alertmanager configuration checks (from the repository root):

```powershell
docker run --rm -v "$(pwd -W):/work" -w /work --entrypoint promtool prom/prometheus:v3.5.0 check rules deploy/prometheus/alerts.yml
docker run --rm -v "$(pwd -W):/work" -w /work --entrypoint promtool prom/prometheus:v3.5.0 test rules tests/promtool/alerts_test.yml
docker run --rm --entrypoint /bin/sh -e ALERTMANAGER_CHECK_CONFIG=1 -e ALERTMANAGER_TEMPLATE=/etc/alertmanager/alertmanager.yml -e SMTP_SMARTHOST=localhost:25 -e SMTP_USERNAME= -e SMTP_PASSWORD= -e SMTP_REQUIRE_TLS=false -e ALERT_EMAIL_FROM=mgkk@example.invalid -e ALERT_EMAIL_TO=ops@example.invalid -e TELEGRAM_BOT_TOKEN=123:test -e TELEGRAM_CHAT_ID=1 -e ALERT_WEBHOOK_URL=http://api:8000/api/v1/alerts/webhook -v "$(pwd -W)/deploy/alertmanager:/etc/alertmanager" prom/alertmanager:v0.28.1
```

In Git Bash prefix the `docker run` calls with `MSYS_NO_PATHCONV=1` so the
container paths are not rewritten.

Manual smoke test with the stack running:

```powershell
# 1. Send a synthetic firing alert
curl -X POST http://localhost:8000/api/v1/alerts/webhook `
  -H "Content-Type: application/json" `
  -d '{"version":"4","alerts":[{"status":"firing","fingerprint":"manual-1","startsAt":"2026-11-14T12:00:00Z","labels":{"alertname":"DeviceDown","device":"core-rtr1","site":"HQ","severity":"critical"},"annotations":{"summary":"Manual test"}}]}'

# 2. Confirm it was stored
curl "http://localhost:8000/api/v1/alerts?status=firing"

# 3. Publish a synthetic live event and watch the UI or a WebSocket client
docker compose exec redis redis-cli PUBLISH mgkk:events '{"type":"syslog_event","event_type":"link_down","device":"core-rtr1","site":"HQ","severity":3,"message":"manual test"}'
```

`alert_events` only receives alerts that Alertmanager forwards; the UI does not
evaluate rules itself. Prometheus samples and alert history therefore have the
same retention limits described in the system-flow guide.
