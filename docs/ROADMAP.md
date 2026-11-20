# Network Monitoring Tool Roadmap

Original version by Mark Anthony Melendres, Oct 24, 2026.

## Stack and assumptions

Phases 0 to 4 deliver a team-ready v1.0 in about 12 to 14 weeks, built on the stack below.

| Layer | Tools |
| --- | --- |
| Frontend | React and TypeScript (Vite), Apache ECharts for graphs, Cytoscape.js for topology maps |
| API and pollers | Python: FastAPI, Pydantic, asyncio, icmplib, pysnmp, netmiko or scrapli |
| Data | PostgreSQL for inventory, users, and alert history; Prometheus for metrics; Redis for events and jobs |
| Alerts and dashboards | Prometheus alert rules, Alertmanager, Grafana |
| Login | Keycloak (OIDC) |
| Deployment | Docker Compose |
| Cisco support | SNMP with Cisco MIBs, plus optional read-only SSH with netmiko or scrapli |
| Device profiles | YAML or JSON files loaded at startup and matched by SNMP sysObjectID, with Python plugins only for non-SNMP access |

The estimates assume one developer working about full time; roughly double them if part-time. Every phase ends with something usable, and all testing happens in a lab, never on the production network.

## How new vendors are added (device profiles)

Supporting a new vendor should mean adding a data file, not changing code. The tool works in layers:

- **Generic baseline:** standard SNMP data (interfaces, uptime, errors, LLDP, bridge tables) works on any device with no vendor knowledge, so an unknown device still shows traffic, status, and utilization.
- **Device profiles:** a small YAML or JSON file per vendor or platform says how to recognize the device (sysObjectID prefix, optional sysDescr pattern) and which extra metrics to collect (MIB, object, unit). Profiles live in a profiles/ folder, are loaded at startup, and can inherit from the baseline.
- **Auto-detection:** when a device is added, the tool reads sysObjectID and sysDescr and picks the best matching profile. No match means the baseline, and the device is flagged as basic metrics only.
- **Plugins:** only vendors that need something other than SNMP (a REST API or SSH) need a small Python plugin, which implements the same collector interface as the built-in SNMP collector.

Example profile for a vendor added later (check object names against a real walk of the device before trusting them):

```yaml
name: fortinet-fortigate
inherits: generic-snmp
match:
  sysObjectID_prefix: 1.3.6.1.4.1.12356
metrics:
  cpu_usage_percent:    { mib: FORTINET-FORTIGATE-MIB, object: fgSysCpuUsage }
  memory_usage_percent: { mib: FORTINET-FORTIGATE-MIB, object: fgSysMemUsage }
```

Cisco is the first vendor profile. Fortinet appears here only as an example of adding a vendor later.

## Timeline at a glance

Each phase ends with a milestone where the tool is usable as it stands. Phases 5 and 6 add about 8 to 10 weeks after v1.0.

| Phase | Focus | Estimate |
| --- | --- | --- |
| 0 | Project setup | 1 week |
| 1 | Inventory and reachability | 2 to 3 weeks |
| 2 | SNMP metrics | 5 weeks |
| 3 | Alerting and live updates | 2 to 3 weeks |
| 4 | Login and security (v1.0) | 2 weeks |
| 5 | Discovery, topology, routing, and Layer 2 | 5 to 7 weeks |
| 6 | Scale and reliability | 3 weeks |
| 7 | Extras | Ongoing |

## Monitored parameters

The parameters below follow the SolarWinds router and switch monitoring lists. The Phase column says where each one is built.

| Parameter | Router | Switch | Source | Phase |
| --- | --- | --- | --- | --- |
| Availability (up or down) | Yes | Yes | ICMP | 1 |
| Response time (latency) | Yes | Yes | ICMP | 1 |
| Packet loss % | Yes | Yes | ICMP, several pings per cycle | 1 |
| Device uptime | Yes | Yes | SNMP sysUpTime | 2 |
| CPU utilization % | Yes | Yes | SNMP | 2 |
| Memory utilization % | Yes | Yes | SNMP | 2 |
| Temperature (if supported) | Yes | Yes | SNMP sensors | 2 |
| Hardware status: fans, power supplies, power redundancy | Yes | Yes | SNMP sensors | 2 |
| Interface or port status (operational) | Yes | Yes | SNMP IF-MIB | 2 |
| Administrative status (enabled or disabled) | Yes | Yes | SNMP IF-MIB | 2 |
| Incoming and outgoing traffic (Mbps) | Yes | Yes | SNMP 64-bit counters | 2 |
| Bandwidth utilization % | Yes | Yes | Counters divided by link speed | 2 |
| Interface or port speed | Yes | Yes | SNMP ifHighSpeed, manual override | 2 |
| Input and output errors | Yes | Yes | SNMP IF-MIB | 2 |
| Packet drops and discards | Yes | Yes | SNMP IF-MIB | 2 |
| CRC errors | Optional | Yes | SNMP EtherLike-MIB | 2 |
| Routing table | Yes | No | SNMP IP-FORWARD-MIB | 5 |
| Routing neighbors (OSPF, BGP) | Yes | No | SNMP OSPF-MIB, BGP4-MIB | 5 |
| Default route changes | Yes | No | Stored default gateway, alert on change | 5 |
| Interface connectivity | Yes | Yes | Status plus LLDP and CDP neighbors | 5 |
| CDP and LLDP neighbors | Yes | Yes | SNMP LLDP-MIB, CDP | 5 |
| VLAN information and membership | No | Yes | SNMP Q-BRIDGE-MIB | 5 |
| MAC address table and learned MACs | No | Yes | SNMP BRIDGE-MIB | 5 |
| Spanning tree (port roles, root bridge, topology changes) | No | Yes | SNMP BRIDGE-MIB | 5 |
| Layer 2 topology | No | Yes | LLDP, CDP, MAC table | 5 |
| Traffic trends | Yes | Yes | Prometheus history, flow data | 6 and 7 |
| Network latency across the network | Yes | No | Scheduled probes to key targets | 7 |
| PoE utilization and consumption | No | Yes | SNMP POWER-ETHERNET-MIB | 7 |
| Switch stacking (member health) | No | Yes | SNMP vendor MIBs | 7 |
| Top applications, protocols, endpoints, and conversations | Yes | No | NetFlow, IPFIX, sFlow | 7 |

**Recommended dashboards:** the router dashboard shows availability, CPU %, memory %, incoming and outgoing Mbps, interface utilization %, packet loss %, interface errors and discards, and temperature when supported. The switch dashboard shows port status (operational and administrative), per-port traffic and utilization, errors, CRC errors, discards, port speed, and hardware health.

**Cisco note:** the SNMP entries in the Source column use the standard MIBs for Cisco devices too. Cisco-specific MIBs fill the gaps: CISCO-PROCESS-MIB and CISCO-MEMORY-POOL-MIB (CPU and memory), CISCO-ENVMON-MIB and CISCO-ENTITY-SENSOR-MIB (temperature, fans, power), CISCO-STACKWISE-MIB (stack members), CISCO-CDP-MIB, CISCO-VTP-MIB (VLANs), and CISCO-POWER-ETHERNET-EXT-MIB (PoE).

## Phase 0: Project setup (1 week)

Phase 0 ends with a skeleton where the whole stack starts with one command.

- [x] Answer the questions under Decide before you start
- [x] Create a monorepo with backend/, frontend/, and deploy/ folders
- [x] Set up Python tooling: uv for packages, Ruff for linting, pytest, and mypy
- [x] Set up the frontend with Vite, React, TypeScript, and ESLint
- [x] Write a Docker Compose file for the API, poller worker, PostgreSQL, Redis, Prometheus, and Grafana
- [x] Add CI that runs linting and tests on every push
- [x] Build a test lab: spare devices, virtual routers in Containerlab or GNS3, or Linux containers running snmpd
- [ ] **(Cisco)** Add Cisco devices to the lab: Cisco Modeling Labs, or GNS3 or Containerlab with images you are licensed to use, or real spare switches and routers (DevNet sandboxes work for quick read-only tests)
- [ ] **(Cisco)** On each lab device: enable SNMP (v3 authPriv preferred), create a read-only SSH user, and check that SSH works and that per-VLAN SNMP access works (community@vlan or a vlan-N context)
- [ ] **(Cisco)** Record SNMP walks from real Cisco devices and replay them with snmpsim for repeatable tests

The optional CSR1000v template in `deploy/lab/cisco/` is ready, but these
Cisco checkboxes stay open until a licensed node is booted and walked.
`tests/fixtures/walks/cisco-iosxe.snmprec` is a reconstructed schema fixture,
not a real capture, and the CSR1000v cannot verify per-VLAN SNMP contexts.

**Done when:** docker compose up starts everything, CI passes, and you can ping and SNMP-walk your lab devices.

## Phase 1: Inventory and reachability (2 to 3 weeks)

Phase 1 is the MVP: add devices and see which ones are up.

- [x] Database tables for sites, devices, and device groups, with Alembic migrations
- [x] FastAPI endpoints to create, read, update, and delete devices
- [x] TypeScript API client generated from FastAPI's OpenAPI schema
- [x] Ping poller as a separate worker that reads its device list from PostgreSQL
- [x] device\_up and ping latency metrics exposed to Prometheus
- [x] Backend endpoint that queries Prometheus for chart data
- [x] UI: device list with status, add and edit forms, and a device page with a latency chart
- [x] Tests for the API and poller logic
- [x] Packet loss %: send several pings per cycle and expose loss next to latency, since response time and packet loss are core health parameters for every device type
- [x] **(Cisco)** Device fields for vendor and platform (IOS, IOS-XE, NX-OS), software version, and model and serial number (from ENTITY-MIB), so the right MIBs are used for each device (platform is stored as `os_family`)
- [x] Vendor and profile are detected automatically from SNMP sysObjectID in Phase 2; until then they are set by hand
- [x] A `profile` field on each device (detected automatically in Phase 2, with a manual override), so devices of any vendor share one inventory

**Done when:** you add a device in the UI and see its status, latency, and packet loss within a minute, and a dead device does not slow the rest.

## Phase 2: SNMP metrics and device profiles (5 weeks)

Phase 2 shows what devices are doing, not just whether they answer.

- [x] Credential profiles for SNMP v2c and v3, stored encrypted
- [x] Poll system name, description, and uptime
- [x] Poll the interface table: status, traffic from the 64-bit ifHC counters, errors, and discards
- [x] Expose counters as true Prometheus counters and graph them with rate()
- [x] Poll CPU and memory for one vendor first, then add others
- [x] UI: interface list per device with traffic and error graphs
- [x] Grafana dashboards stored as code in deploy/
- [x] Metric labels limited to device, interface, and site
- [x] Bandwidth: read each interface's link speed (ifHighSpeed), with a manual override in the UI for virtual and tunnel interfaces
- [x] Bandwidth: utilization metric, in and out rate divided by link speed
- [x] UI: bandwidth view per device and per link with current in and out rate, peak, and 24-hour, 7-day, and 30-day ranges
- [x] Hardware health where supported: temperature, fan status, power supply status, and power redundancy (SNMP ENTITY-SENSOR-MIB or vendor MIBs)
- [x] Administrative status (enabled or manually disabled) polled next to operational status for every interface and port
- [x] CRC and FCS errors per port (EtherLike-MIB) for switches, tracked alongside input and output errors and discards
- [x] Default dashboards by device type: a router dashboard (availability, CPU %, memory %, in and out Mbps, interface utilization %, packet loss %, errors and discards, temperature) and a switch dashboard (port and admin status, per-port traffic and utilization, errors, CRC errors, discards, port speed, hardware health), in Grafana and as summary tiles on the device page
- [x] **(Cisco)** Cisco profile built on the generic baseline profile, so standard IF-MIB, uptime, and error counters use one code path for every vendor
- [x] **(Cisco)** CPU from CISCO-PROCESS-MIB and memory from CISCO-MEMORY-POOL-MIB (or CISCO-ENHANCED-MEMPOOL-MIB), with NX-OS using CISCO-SYSTEM-EXT-MIB; keep a per-platform table of which OIDs to use
- [x] **(Cisco)** Temperature, fans, and power supplies from CISCO-ENVMON-MIB or ENTITY-SENSOR-MIB with CISCO-ENTITY-FRU-CONTROL-MIB, whichever the platform supports
- [x] **(Cisco)** Switch stack member status and role (CISCO-STACKWISE-MIB) on stackable Catalyst switches
- [x] **(Cisco)** Optional read-only SSH collection (netmiko or scrapli) for data SNMP lacks, with parsed show output and strict per-device session limits
- [x] Device profile format: one YAML or JSON file per vendor or platform with match rules (sysObjectID prefix, optional sysDescr pattern), the metrics to collect (MIB, object, unit, label), and an optional `inherits` field
- [x] Profile loader: load every file in profiles/ at startup, validate it against a schema, and fail with a clear message on a bad file, so a new vendor needs no code change
- [x] Generic baseline profile: standard IF-MIB, uptime, error counters, LLDP, and BRIDGE-MIB data that works on any SNMP device with no vendor knowledge
- [x] Auto-detection: when a device is added, read sysObjectID and sysDescr, pick the best matching profile, fall back to the baseline when nothing matches, and flag the device as basic metrics only
- [x] Profile coverage view: which devices use which profile, and which only have basic metrics
- [x] Profile flags for vendor quirks the engine understands, such as per-VLAN walks for Cisco, so the profile format stays small
- [x] Collector types: snmp is built in, and plugins handle devices that need a REST API or SSH; plugins implement the same collector interface and run only when a profile asks for them
- [x] Profile tests: every profile is tested against a recorded SNMP walk replayed with snmpsim, with units and value ranges checked (for example percentages between 0 and 100)

**Done when:** interface traffic graphs for your lab devices match what the devices themselves report, and a device from a vendor with no profile still shows basic interface metrics and is flagged as needing a profile.

## Phase 3: Alerting and live updates (2 to 3 weeks)

Phase 3 tells you about problems while nobody is watching the screen.

- [x] Alert rules for device down, high latency, interface down, high utilization, and rising errors
- [x] Alertmanager routes to email and one chat app, such as Slack, Teams, or Telegram
- [x] Alertmanager webhook into FastAPI that stores alert history in PostgreSQL
- [x] Pollers publish status changes to Redis, and FastAPI pushes them to browsers over WebSockets
- [x] UI: active alerts, alert history, acknowledge, and silence
- [x] Maintenance windows, so planned work doesn't trigger alerts
- [x] Bandwidth alerts: sustained utilization above a threshold (for example 80% for 10 minutes), and a normally busy link that drops to near zero
- [x] Alert rules for packet loss, high CPU, high memory, high temperature, fan failure, power supply failure, and lost power redundancy
- [x] **(Cisco)** Syslog (`logging host`) and SNMP traps (`snmp-server host`) pointed at the monitoring server, for instant link, stack, and power events
- [x] **(Cisco)** Alert rules for stack member loss and stack master change
- [x] Profiles can ship default alert rules and thresholds (for example a vendor's high-temperature limit), loaded with the profile; the global rules still apply to every device

**Done when:** you unplug a lab device, get notified within three minutes, and see the UI update without a refresh.

## Phase 4: Login and security (2 weeks)

Phase 4 delivers v1.0: safe for a team to run on a real network.

- [x] Keycloak login (OIDC) with admin, operator, and viewer roles
- [x] Optional Active Directory or LDAP sign-in through Keycloak
- [x] Token checks on every API endpoint and WebSocket
- [x] HTTPS through a reverse proxy such as Caddy, Traefik, or Nginx
- [x] Only the proxy is reachable; PostgreSQL, Redis, Prometheus, and Alertmanager stay internal
- [x] Encryption keys and other secrets kept out of the repo
- [x] Audit log of who changed what
- [x] Deployment on a management network or behind a VPN
- [x] **(Cisco)** SNMP v3 authPriv on production devices, a read-only SSH user with privilege level 1 (or a TACACS+ read-only role), no enable password stored, and SSH access limited to the monitoring server's IP
- [x] Profiles contain no secrets; profile files are version-controlled, validated before loading, and only admins can change them through the UI

**Done when:** teammates sign in with their own accounts, see only what their role allows, and no internal service is reachable from outside.

## Phase 5: Discovery, topology, routing, and Layer 2 (5 to 7 weeks)

Phase 5 finds devices for you and shows how they connect. It also reads routing and Layer 2 data (routes, routing neighbors, VLANs, MAC tables, spanning tree) from routers and switches.

- [x] Subnet scan that finds devices with a ping sweep plus an SNMP check
- [x] Device type and vendor identified from SNMP sysObjectID and sysDescr
- [x] Links read from LLDP neighbor tables, plus CDP for Cisco gear
- [x] Links stored in PostgreSQL and refreshed on a schedule
- [x] Topology map in Cytoscape.js, colored by device status and link utilization
- [x] Routing table per router (SNMP IP-FORWARD-MIB), kept as scheduled snapshots in PostgreSQL rather than per-route metrics
- [x] Routing neighbors and their state for OSPF and BGP (SNMP), exposed as neighbor counts and up or down state per device, with neighbor detail kept in PostgreSQL
- [x] Default route change detection: store the current default gateway, record a change event, and alert when it differs (adds the alert rule to Phase 3's Alertmanager setup)
- [x] Interface connectivity map: each interface's operational status together with what is connected to it (LLDP or CDP neighbor, or learned MAC)
- [x] VLAN list and VLAN membership per port (SNMP Q-BRIDGE-MIB)
- [x] MAC address table: learned MACs per switch port, refreshed on a schedule and stored in PostgreSQL, never used as metric labels
- [x] Spanning tree: port roles and states, root bridge, and topology change counters (SNMP BRIDGE-MIB), with an alert on root bridge change or topology change
- [x] Layer 2 topology: switch-to-switch and switch-to-host links built from LLDP, CDP, and the MAC table, drawn on the same Cytoscape map
- [x] **(Cisco)** Neighbors from CISCO-CDP-MIB and LLDP-MIB; platform and version identified from sysObjectID (1.3.6.1.4.1.9) and ENTITY-MIB
- [x] **(Cisco)** VLAN list and trunks from CISCO-VTP-MIB, and port membership from CISCO-VLAN-MEMBERSHIP-MIB
- [x] **(Cisco)** Per-VLAN MAC tables and spanning tree: walk BRIDGE-MIB once per VLAN using community@vlan (v2c) or a vlan-N context (v3), rate-limited, since Cisco keeps these per VLAN
- [x] **(Cisco)** Routing table and OSPF and BGP neighbors from SNMP, with optional show-command parsing over SSH where SNMP data is incomplete
- [x] Discovery uses the profile engine: identify vendor and platform from sysObjectID, assign the matching profile, and send unrecognized devices to a needs-profile queue

**Done when:** you point it at a lab subnet and get a correct map of its devices and links.

## Phase 6: Scale and reliability (3 weeks)

Phase 6 keeps polls on schedule as the network grows and helps the tool survive failures.

- [x] Polling moved to a job queue (arq or Celery) with several workers
- [x] Load test with simulated SNMP devices (snmpsim) at your target device count
- [x] Poll duration and missed polls tracked as metrics
- [x] Long-term storage through longer Prometheus retention or VictoriaMetrics
- [x] Automated PostgreSQL backups, plus a tested restore
- [x] Alert when a poller worker stops reporting
- [x] Always-firing heartbeat alert to an outside service, which warns you if it ever stops arriving
- [x] Bandwidth history: recording rules for hourly and daily averages and peaks, so month-long graphs and 95th-percentile figures stay fast
- [x] **(Cisco)** Limit concurrent SSH sessions per device (VTY lines are scarce), reuse connections, and rate-limit per-VLAN SNMP walks so large switches aren't overloaded

**Done when:** a load test at your target scale keeps polls on schedule, and you have restored the system from a backup.

## Phase 7: Extras (ongoing)

Phase 7 has no fixed order: pick items as your users ask for them.

- [ ] SNMP trap and syslog receiver for instant device events
- [ ] Config backups and change diffs over SSH, using netmiko or scrapli
- [ ] NetFlow and sFlow top talkers with goflow2
- [ ] Monthly uptime and SLA reports with PDF export
- [ ] Mobile-friendly UI or an installable PWA
- [ ] Plugin system for vendor-specific checks
- [ ] Bandwidth reports: daily and monthly totals, peak, and 95th percentile per link, with CSV or PDF export
- [ ] Scheduled WAN speed tests (Speedtest CLI or iperf3) to compare real throughput with the link's rated speed
- [ ] Flow analysis views: top applications, top protocols (TCP, UDP, ICMP), top endpoints, network conversations, and traffic trends, built on the NetFlow and sFlow collection above
- [ ] Switch extras: PoE utilization and consumption per switch and per port (POWER-ETHERNET-MIB), and switch stack member status and health
- [ ] Network latency probes: scheduled latency and loss checks to key targets (default gateway, DNS, internet, other sites) to measure delay across the network, not only to each device
- [ ] **(Cisco)** Config backups and change diffs from show running-config over SSH, with secrets stripped before storing
- [ ] **(Cisco)** Flow analysis from Flexible NetFlow (IOS and IOS-XE) or NX-OS NetFlow into the same goflow2 pipeline
- [ ] **(Cisco)** PoE detail from CISCO-POWER-ETHERNET-EXT-MIB in addition to POWER-ETHERNET-MIB
- [ ] **(Cisco)** Optional RESTCONF (IOS-XE) and NX-API (NX-OS) collection as a more structured alternative to SSH
- [ ] Profile editor in the UI with an OID tester: walk a device, show what it returns, and test a profile against it before saving
- [ ] Import or convert profiles from open-source projects such as LibreNMS, Zabbix templates, or snmp\_exporter modules, checking each project's license

## Risks to watch

Vendor differences and credential security are the risks most likely to cost you time.

| Risk | What to do |
| --- | --- |
| Each vendor exposes SNMP data differently | Fully support one vendor before adding the next, and keep vendor logic in its own modules |
| The server holds credentials for your whole network | Encrypt them, limit who can read them, and never expose the server to the internet |
| Too many metric labels slow Prometheus down | Keep labels to device, interface, and site |
| Scope creep delays v1.0 | Meet each phase's done-when before starting the next |
| Python slows down at large scale | Measure in Phase 6, then move only the slow component to Go or Rust |
| Routing, VLAN, and MAC tables are large and change often | Store them as scheduled snapshots in PostgreSQL, never as per-entry Prometheus metrics or labels |
| Flow data can be very large | Use sampling, keep aggregates and top-N per interval instead of raw flows, and set a retention limit |
| Cisco keeps VLAN-specific tables per VLAN | Walk once per VLAN with community@vlan or v3 contexts, rate-limit the walks, and cache results |
| SSH sessions are limited on Cisco devices | Cap sessions per device, reuse connections, prefer SNMP, and use SSH only for data SNMP can't provide |
| MIB support differs between IOS, IOS-XE, and NX-OS | Keep a per-platform OID table, test each platform in the lab, and fall back to standard MIBs when a Cisco MIB is missing |
| Cisco lab images need a license | Use Cisco Modeling Labs or images you are licensed to use, and replay recorded SNMP walks with snmpsim for repeatable tests |
| A vendor's MIBs differ between models and firmware | Test every profile against recorded walks from real devices, allow per-model overrides, and show which metrics returned no data |
| The profile format grows too complex | Keep the format small, add engine features (such as per-VLAN walks) as named flags, and version the profile schema |
| A wrong profile gives wrong numbers silently | Validate units and value ranges, flag profiles whose metrics return nothing, and require a recorded walk in each profile's tests |

## Decide before you start

These seven answers change the scope, so settle them in Phase 0.

- [x] How many devices to support now, and in two years
- [x] Which vendors and device types: routers, switches, firewalls, servers
- [ ] Who will use it, and whether they sign in with Active Directory
- [ ] Where it runs: an on-prem server, a VM, or the cloud
- [ ] Which notification channels your team actually reads
- [ ] **(Cisco)** Which Cisco platforms and software versions you run (IOS, IOS-XE, NX-OS), and whether SNMP alone is enough or you also want read-only SSH access
- [ ] How new profiles get written: by hand in YAML, imported from open-source projects, or both

## Appendix: Tools and frameworks

Everything the roadmap uses, grouped by area.

### Frontend

| Tool | Used for |
| --- | --- |
| React and TypeScript | UI and type safety |
| Vite | Dev server and build |
| ESLint | Frontend linting |
| Apache ECharts | Traffic, latency, and error graphs |
| Cytoscape.js | Topology maps (Phase 5) |
| TanStack Query | Fetching and caching API data |
| openapi-typescript or Orval | Generating the TypeScript client from FastAPI's OpenAPI schema |
| Vitest and Playwright | Unit tests and end-to-end tests |

### Backend and pollers

| Tool | Used for |
| --- | --- |
| Python 3.12 or newer | Main language |
| FastAPI and Pydantic | API and data validation |
| asyncio | Concurrent polling |
| SQLAlchemy 2.0, Alembic, asyncpg | Database access and migrations |
| icmplib | Ping and latency checks |
| pysnmp | SNMP v2c and v3 polling (check which fork is actively maintained when you start) |
| netmiko or scrapli | SSH access, config backups (Phase 7) |
| prometheus-client | Exposing metrics |
| redis-py | Events and job queue access |
| arq or Celery | Job queue and multiple workers (Phase 6) |
| cryptography (Fernet) | Encrypting stored credentials |
| structlog | Structured logs |
| SNMP MIBs: IF-MIB, EtherLike-MIB, ENTITY-SENSOR-MIB, HOST-RESOURCES-MIB, BRIDGE-MIB, Q-BRIDGE-MIB, LLDP-MIB, IP-FORWARD-MIB, OSPF-MIB, BGP4-MIB, POWER-ETHERNET-MIB | Interfaces, CRC errors, hardware sensors, CPU and memory, switching, routing, and PoE data |
| Cisco MIBs: CISCO-PROCESS-MIB, CISCO-MEMORY-POOL-MIB, CISCO-ENHANCED-MEMPOOL-MIB, CISCO-SYSTEM-EXT-MIB, CISCO-ENVMON-MIB, CISCO-ENTITY-SENSOR-MIB, CISCO-ENTITY-FRU-CONTROL-MIB, CISCO-STACKWISE-MIB, CISCO-CDP-MIB, CISCO-VTP-MIB, CISCO-VLAN-MEMBERSHIP-MIB, CISCO-POWER-ETHERNET-EXT-MIB | Cisco CPU, memory, environment, stacks, VLANs, CDP, and PoE data |
| RESTCONF (IOS-XE) and NX-API (NX-OS) | Optional structured alternatives to SSH for Cisco devices (Phase 7) |
| PyYAML or ruamel.yaml, Pydantic | Loading and validating device profiles (Phase 2) |

### Python tooling

| Tool | Used for |
| --- | --- |
| uv | Packages and virtual environments |
| Ruff | Linting and formatting |
| pytest, pytest-asyncio | Tests |
| mypy | Type checking |
| testcontainers | Tests against real PostgreSQL and Redis |

### Data, metrics, and alerting

| Tool | Used for |
| --- | --- |
| PostgreSQL | Inventory, users, alert history, links |
| Redis | Events, WebSocket fan-out, job queue |
| Prometheus | Metrics storage and alert rules |
| Alertmanager | Routing, grouping, silences |
| Grafana | Dashboards stored as code |
| VictoriaMetrics | Long-term metric storage (Phase 6, optional) |
| snmp\_exporter | Optional shortcut for basic SNMP metrics |

### Security and deployment

| Tool | Used for |
| --- | --- |
| Keycloak | OIDC login, roles, optional AD or LDAP |
| Caddy, Traefik, or Nginx | HTTPS reverse proxy |
| Docker and Docker Compose | Running the whole stack |
| GitHub Actions | CI: lint and tests on every push |

### Lab and testing

| Tool | Used for |
| --- | --- |
| Containerlab or GNS3 | Virtual routers and network topologies |
| Linux containers with snmpd | Cheap SNMP test devices |
| snmpsim | Simulating many SNMP devices for load tests |
| Locust or k6 | API load testing |
| Cisco Modeling Labs, DevNet sandboxes | Cisco lab devices (GNS3 and Containerlab also work with images you are licensed to use) |
| Recorded SNMP walks (one per profile) | Test data for profile tests, replayed with snmpsim |

### Extras (Phase 7)

| Tool | Used for |
| --- | --- |
| goflow2 | NetFlow and sFlow collection |
| rsyslog, Vector, or a Python syslog listener | Receiving device logs |
| WeasyPrint | PDF uptime and SLA reports |
| Speedtest CLI or iperf3 | Scheduled WAN speed tests |
