# Phase 6: Scale and reliability

Phase 6 is sized for 100 devices now and 200 devices in two years. The poller
uses the Redis-backed arq queue already included in the Compose stack. The
scheduler puts due devices in deadline order, and each device is an independent
job with a single-flight lock. Workers pull jobs concurrently, so a long poll
uses one worker slot rather than blocking a sequential device loop. Configure
several replicas and worker concurrency based on the load run; do not infer
capacity from device count alone. Interface count, VLAN count, protocol timeouts,
and the poll interval determine the actual work.

## Queue, sessions, and VLAN walks

Run multiple workers with:

```powershell
docker compose up -d --scale poller-worker=4
docker compose ps poller-worker
```

`WORKER_MAX_CONCURRENCY` controls jobs per worker. Poll jobs have a bounded
timeout and a Redis lock per device; keep `POLL_LOCK_TTL_SECONDS` above
`WORKER_JOB_TIMEOUT_SECONDS`. Queue depth and schedule lag are exported for
capacity checks. SNMP is preferred. When a profile enables SSH, one Netmiko
connection is reused for that device's command batch, and per-device session
semaphores plus the poll lock prevent parallel sessions to the same device.
Profiles also bound VLAN walks per poll and cache results for
`vlan_walk_interval_seconds`; tune `max_vlan_walks` and the interval against
the switch control-plane capacity. A Redis key enforces the walk interval
across worker replicas, even when consecutive polls land on different workers.

## Load test procedure

Use a lab database and isolated SNMP simulator data only. The load-test overlay scales
`snmpsim` replicas that replay the generic recorded walk. The test inventory
uses the `phase6-snmpsim` profile label to isolate its metrics. Provision the
current 100 and projected 200 targets from those replicas' container IPs:

```powershell
docker compose -f compose.yaml -f deploy/docker-compose.loadtest.yml up -d --build --scale snmpsim-load=200 --scale poller-worker=4 migrate postgres redis poller-worker poll-scheduler api prometheus snmpsim-load
$simIps = docker compose -f compose.yaml -f deploy/docker-compose.loadtest.yml ps -q snmpsim-load | ForEach-Object { docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' $_ }
New-Item -ItemType Directory -Force .lab | Out-Null
ConvertTo-Json -InputObject @($simIps) | Set-Content .lab/snmpsim-ips.json
docker cp .lab/snmpsim-ips.json mgkk-monitoring-tool-api-1:/tmp/snmpsim-ips.json
docker exec mgkk-monitoring-tool-api-1 python -m scripts.seed_snmpsim_load --ips-file /tmp/snmpsim-ips.json --count 100 --interval 60
```

After 10 cycles, run the same measurement commands below. Then add the
projected inventory and repeat at 200:

```powershell
docker exec mgkk-monitoring-tool-api-1 python -m scripts.seed_snmpsim_load --ips-file /tmp/snmpsim-ips.json --count 200 --interval 60
```

Use the actual configured poll interval, worker count, `WORKER_MAX_CONCURRENCY`,
interface count, and expected per-VLAN walk profile. Keep each measurement run
long enough to cover at least 10 poll cycles after warm-up.

Capture the measurement window from Prometheus and the host:

```powershell
docker compose exec -T prometheus wget -qO- "http://localhost:9090/api/v1/query?query=histogram_quantile(0.95%2Csum%20by%20(le%2Cprofile)(rate(poll_duration_seconds_bucket%7Bprofile%3D%22phase6-snmpsim%22%7D%5B10m%5D)))"
docker compose exec -T prometheus wget -qO- "http://localhost:9090/api/v1/query?query=sum%20by%20(profile%2Creason)(increase(poll_missed_total%7Bprofile%3D%22phase6-snmpsim%22%7D%5B10m%5D))"
docker stats --no-stream
```

For each scale, record the UTC start/end, simulator fixture and target shape,
worker replicas and concurrency, poll interval, queue depth, poll duration p50
and p95, missed polls, CPU and memory per service, and whether the acceptance
schedule was met. Do not mark the scale complete until the 200-device run has
no missed polls attributable to queue backlog and all target cycles complete
within the configured interval. Store the results in
`docs/phase-6-load-results.md`; simulated data does not prove real-device
control-plane capacity.

## Poller and external heartbeat alerts

Prometheus alerts on a missing or stale poller heartbeat and failed worker
scrapes. `Watchdog` is always firing and Alertmanager sends it every minute to
`HEARTBEAT_WEBHOOK_URL`. Set that to an external dead-man's-switch endpoint
that accepts Alertmanager webhook POSTs and notifies you when check-ins stop.
Keep the external monitor outside this Compose host and test it by stopping
delivery temporarily, then confirm a missing-heartbeat notification arrives.

## Retention and bandwidth history

The stack retains raw Prometheus samples for 180 days by default, with a
configurable 80 GB cap. Set `PROMETHEUS_RETENTION_SIZE` below 80-85% of the
allocated Prometheus volume and monitor free space. Hourly and daily recording
rules retain average, peak, and p95 traffic summaries per interface. The raw
5-minute traffic series remain the source for percentiles; use recorded p95
series for hourly and daily percentile charts. Prometheus local storage is
single-node and needs local disk; consider VictoriaMetrics if measured disk or
query load exceeds this deployment's capacity.

## PostgreSQL backup and restore

The `postgres-backup` service writes daily custom-format dumps to `./backups`
and removes dumps older than `POSTGRES_BACKUP_RETENTION_DAYS` (14 by default).
Back up that directory off-host as part of the site's backup policy.

Check the generated dump and restore it into a disposable database. From a
PowerShell session with PostgreSQL client tools available, using a backup copied
to the repository's `backups` directory:

```powershell
$env:PGHOST = "localhost"
$env:PGPORT = "5433"
$env:PGUSER = "mgkk"
$env:PGPASSWORD = "<database password>"
pg_restore --list .\backups\mgkk-<timestamp>.dump
docker compose exec -T postgres sh -c 'PGHOST=127.0.0.1 PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" /backup-scripts/restore-check.sh /backups/mgkk-<timestamp>.dump restore_check_phase6'
```

Use the mounted script path `/backup-scripts/restore-check.sh` in the command
above. The script refuses database names without the `restore_check_` prefix
and never drops a successful restore; remove that disposable database manually
after recording the result. Record the restore command, database name, revision
count, and completion time in `docs/phase-6-restore-results.md`.

## Acceptance record

Add real command output to the load and restore result files. The acceptance
criteria remain a successful 200-device on-schedule load run and a verified
restore from an automated backup. Configuration and scripts alone do not count
as those results.
