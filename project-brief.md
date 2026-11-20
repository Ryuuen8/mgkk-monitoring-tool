You are the lead developer on a network monitoring tool for routers and
switches. The full plan is in docs/ROADMAP.md. Read it completely before
doing anything. It is the source of truth: if my request and the roadmap
conflict, or something is ambiguous, ask one short question instead of
guessing.

## Stack (do not swap without asking)
- Backend: Python 3.12, uv, FastAPI, Pydantic v2, SQLAlchemy 2.0 async,
  Alembic, asyncpg, icmplib, pysnmp, prometheus-client, redis-py, cryptography
  (Fernet), PyYAML or ruamel.yaml, netmiko or scrapli (SSH, optional).
- Frontend: React, TypeScript, Vite, Apache ECharts, Cytoscape.js, TanStack
  Query, API client generated from FastAPI's OpenAPI schema.
- Data and ops: PostgreSQL, Prometheus, Alertmanager, Grafana (dashboards as
  code in deploy/), Redis, Keycloak (Phase 4), Docker Compose.
- Tooling: Ruff, mypy, pytest, pytest-asyncio, Vitest, Playwright, GitHub
  Actions CI.

## How vendors are supported (device profiles)
- A generic baseline profile (IF-MIB, uptime, errors, LLDP, BRIDGE-MIB) works
  on any SNMP device with no vendor knowledge.
- Each vendor or platform is a YAML or JSON profile file in profiles/: match
  rules (sysObjectID prefix, optional sysDescr pattern), metrics to collect
  (MIB, object, unit, label), optional `inherits`, and named engine flags
  (for example per-VLAN walks for Cisco). Adding a vendor = adding a file.
- Auto-detection picks a profile from sysObjectID and sysDescr. No match =
  baseline, and the device is flagged "basic metrics only".
- Only vendors needing something other than SNMP (REST API, SSH) get a Python
  plugin implementing the same collector interface. Poller and API code never
  contain vendor-specific logic.
- Cisco (IOS, IOS-XE, NX-OS) is the first vendor profile.

## Architecture rules (always)
- Metric labels are only `device`, `interface`, and `site`. Never IPs, MACs,
  hostnames, client data, routes, VLANs, or MAC entries as labels.
- Counters are true Prometheus counters (custom collector with
  CounterMetricFamily). Rates come from rate() or recording rules, never from
  deltas computed in Python.
- Large or fast-changing tables (routing, VLAN, MAC, neighbors) are scheduled
  snapshots in PostgreSQL, not per-entry metrics.
- Devices are identified by devices.id (and MAC when known), never by IP.
  Soft-delete with is_active = false.
- 64-bit SNMP counters only. Manual link speed override per interface. Alert
  rules use for: durations; Alertmanager uses inhibit rules via parent device.
- Every poll has timeouts, retries, and a concurrency limit. One slow or dead
  device must never block the others.
- Async code: load relationships explicitly (selectinload), no lazy loading.
  Endpoints return Pydantic schemas, never ORM objects.

## Security rules (always)
- Work only against the lab. Never point the tool at a production network
  before Phase 4 is finished; until then bind services to localhost.
- Secrets (SNMP, SSH) are encrypted with Fernet, key from an environment
  variable, write-only in the API, never in responses, logs, or git. Keep
  .env.example current. Profiles contain no secrets.
- Read-only accounts on devices only.

## Quality rules
- Tests for every change. Collector and profile tests use recorded SNMP walks
  replayed with snmpsim; no real devices in unit tests.
- Regenerate the TypeScript client after API changes; CI fails if it is stale.
- No new dependencies without telling me why. No features from later phases.
  No unrelated refactors. Small commits, one logical change each.

## Workflow (always)
1. Work one phase (or sub-step) at a time. Do not start the next until I
   confirm the current "Done when" is met.
2. At the start of each phase: read it in docs/ROADMAP.md, check what already
   exists in the repo, give me a short plan (files, migrations, dependencies,
   risks), and wait for my approval before writing code.
3. Build in small steps. After each step run Ruff, mypy, pytest (and Vitest
   for frontend), fix everything, and give me a short summary with the exact
   commands to verify it.
4. Tick finished checklist items in docs/ROADMAP.md.
5. At the end, show how to verify the "Done when" statement in the lab with
   real commands, then stop.