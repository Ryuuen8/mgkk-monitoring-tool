# Deployment on a management network

The stack is designed for an on-prem Linux VM on a management VLAN, reached by
the NOC team directly or through a VPN. Only Caddy publishes host ports.
PostgreSQL, Redis, Prometheus, Alertmanager, Keycloak, Grafana, the API, the
poll scheduler, the poller workers, and the syslog receiver stay on Docker's
internal network.

## Network layout

```
NOC workstation / VPN
        |  HTTPS 443 (internal DNS + internal CA)
        v
   [ Caddy ]  mgkk-edge
        |  http
        v
   [ frontend, API, Keycloak, Grafana, Prometheus, Alertmanager ]
        |  mgkk-internal (internal: true)
        v
   [ PostgreSQL, Redis, poll scheduler, poller workers, syslog ]
```

- `edge`: Caddy, frontend, API, Keycloak, Grafana.
- `internal`: every service, including PostgreSQL and Redis; marked
  `internal: true`, so containers there have no route to the host or internet
  unless another attached network provides it.
- `egress`: only Alertmanager joins this bridge for outbound SMTP and Telegram;
  it is not attached to `edge`, so Caddy cannot reach it.
- `hostmetrics`: only Prometheus joins this bridge, so it can scrape the
  optional Windows host temperature exporter. No service publishes a host
  port; see [Host CPU temperature](./host-metrics.md).
- The workers and syslog receiver join `edge` only when they need outbound
  access; they never publish ports. The lab override publishes syslog on
  loopback for local testing.
- The bridges use pinned subnets (`EDGE_SUBNET`, `INTERNAL_SUBNET`,
  `EGRESS_SUBNET`). Change them if they overlap the management or device
  networks; an overlap makes the poller treat device addresses as locally
  connected, and every check fails with 100% loss.

### Firewall rules

| Source | Destination | Port | Purpose |
|---|---|---|---|
| NOC subnet / VPN pool | monitor VM | 443/tcp, 443/udp | UI and API through Caddy (HTTP/3 optional) |
| NOC subnet / VPN pool | monitor VM | 80/tcp | Redirect to HTTPS; may be closed |
| Device management subnet | monitor VM | 5514/udp and 5514/tcp | Syslog, only if you forward device logs |
| Monitor VM | device management subnet | 161/udp, 22/tcp, 443/tcp | SNMP polls, SSH/RESTCONF checks |
| Monitor VM | internet or vendor relay | 443/tcp, 25/tcp | Telegram and SMTP alerts, if enabled |
| NOC subnet / VPN pool | any internal service port | — | Must be blocked |

Do not publish 3000 (Grafana), 8000 (API), 9090 (Prometheus), 9093
(Alertmanager), 8080 (Keycloak), 5432 (PostgreSQL), 6379 (Redis), 9101
(worker metrics), or 9102 (scheduler metrics). Reach them only through Caddy
URL paths or an SSH tunnel for administration.

## Poll scheduler and workers

`poll-scheduler` reads the active device schedule from PostgreSQL, keeps due
times in a Redis sorted set, and enqueues one arq job per due device. Jobs are
ordered by due time, each device has a single-flight lock, and a slow poll only
occupies its own worker slot. The lock TTL (`POLL_LOCK_TTL_SECONDS`) must stay
above the job timeout (`WORKER_JOB_TIMEOUT_SECONDS`).

Scale the workers horizontally; Docker DNS exposes every replica to
Prometheus:

```bash
docker compose up -d --scale poller-worker=2
docker compose ps poller-worker
docker compose logs -f poll-scheduler
```

Each worker runs `WORKER_MAX_CONCURRENCY` jobs (10 by default). Keep the total
capacity comfortably above `devices / poll_interval`; check the queue and lag
metrics after a change:

```bash
docker compose exec -T poller-worker python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:9101/metrics').read().decode())" | grep -E 'poller_worker|poll_duration'
docker compose exec -T poll-scheduler python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:9102/metrics').read().decode())" | grep -E 'poller_queue_depth|poller_scheduler'
```

## Host setup

1. Install Docker Engine and the Compose plugin on the VM.
2. Create DNS records for `monitor.<domain>` and `auth.<domain>` pointing at
   the VM's management address.
3. Copy the repository to `/opt/mgkk`, then create `.env` from `.env.example`
   with mode `600`, owned by the deployment user.
4. Set at least:

   ```dotenv
   KEYCLOAK_PUBLIC_URL=https://auth.<domain>
   KEYCLOAK_REALM=mgkk
   KEYCLOAK_ADMIN_PASSWORD=<generated>
   ENCRYPTION_KEY=<generated Fernet key>
   ALERT_WEBHOOK_TOKEN=<generated>
   POSTGRES_PASSWORD=<generated>
   GRAFANA_ADMIN_PASSWORD=<generated>
   ```

5. Create the internal TLS certificate and key outside git (for example under
   `/etc/mgkk/certs`), then set the Caddy certificate paths in your deployment
   override or Caddyfile. For the lab, `deploy/caddy/generate-lab-cert.sh`
   creates a local CA and certificate for `monitor.mgkk.internal` and
   `auth.mgkk.internal`; for production, use your organization's internal CA.
6. Start the stack:

   ```bash
   docker compose --env-file .env --env-file .env.lab up -d
   ```

   Use only `--env-file .env` when your deployment override does not need lab
   values.

## Caddy and TLS

Caddy terminates TLS and proxies:

- `https://monitor.<domain>` to the frontend container, which proxies `/api`
  and `/api/v1/ws/events` to the API.
- `https://auth.<domain>` to Keycloak.
- `https://grafana.<domain>` to Grafana.

Set `MONITOR_HOST`, `AUTH_HOST`, `GRAFANA_HOST`, `TLS_CERT_FILE`, and
`TLS_KEY_FILE` in the environment. In the default setup the certificate
directory is mounted read-only at `/certs`.

Trust the issuing CA on NOC workstations. Caddy redirects HTTP to HTTPS. Keep
the certificate and key out of git; only their paths belong in configuration.
If you use an internal CA, renew the certificate before expiry and reload
Caddy (`docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile`).

## Management network and VPN

- Put the VM on a dedicated management VLAN; do not route it to user or guest
  networks.
- If the NOC is remote, terminate a VPN on the management VLAN and allow only
  the VPN pool to reach 443. Do not expose Caddy to the internet.
- Restrict outbound access from the monitoring VM to the device management
  subnet and the alert relays it needs.
- Bind the optional syslog listener to the management address
  (`127.0.0.1:5514` in the lab override) and open it to device subnets only.

## Keycloak and AD

Keycloak publishes no host port. Realm import, the one-shot configuration job,
AD/LDAP federation, and the group-to-role mapping are described in
[deploy/keycloak/README.md](../deploy/keycloak/README.md). The API validates
tokens on every HTTP route and WebSocket and fails closed if OIDC is not
configured.

## Development vs production

`compose.dev.yaml` publishes service ports and disables TLS assumptions for
local work. Never use it on a management network. Production uses
`compose.yaml` plus the lab override only when you actually need the lab certs
and loopback syslog. Confirm publication with:

```bash
docker compose ps --format '{{.Name}} {{.Ports}}'
```

Only `caddy` should show published `80`/`443` ports in production (plus
loopback syslog if enabled).

## Verification

```bash
docker compose ps
docker compose exec -T caddy caddy validate --config /etc/caddy/Caddyfile
curl -fsS --cacert /path/to/internal-ca.pem https://monitor.<domain>/api/health
curl -fsS --cacert /path/to/internal-ca.pem https://auth.<domain>/realms/mgkk/.well-known/openid-configuration
```

From a host outside the management network, confirm every internal port is
unreachable. Then sign in through the browser with an AD-backed account and
confirm the role badge matches the assigned group.

See [Cisco device hardening](./cisco-hardening.md) for device-side settings and
[Secrets and key rotation](./secrets.md) for key handling.
