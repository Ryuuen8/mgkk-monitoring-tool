# Recording SNMP walks for profile tests

Profile tests never touch a real device. Each platform gets a recorded walk
that `snmpsim` replays on loopback, so tests are fast, deterministic and safe.

The capture script only walks the OIDs listed in a catalog, so a fixture stays
small and contains only what the profiles need.

## Before you start

- Use a lab device only. Never point this at production while Phase 4 is open.
- The device needs a read-only SNMPv3 authPriv user (preferred) or a lab-only
  v2c community.
- Put the credentials in `.env.lab` (git-ignored):

  ```dotenv
  LAB_CISCO_HOST=172.31.50.10
  LAB_CISCO_SNMP_V3_USER=lab-monitor
  LAB_SNMP_V3_AUTH_PASSPHRASE=...
  LAB_SNMP_V3_PRIV_PASSPHRASE=...
  ```

  For v2c, set `LAB_CISCO_V2C_COMMUNITY` (or reuse
  `LAB_SNMP_V2C_COMMUNITY`).

## Capture

From the repository root:

```powershell
uv run python backend/scripts/capture_snmp_walk.py --platform cisco-iosxe
```

The script reads `deploy/lab/walks/cisco-iosxe.json`, walks each named group
once over SNMPv3 authPriv and writes:

```
tests/fixtures/walks/cisco-iosxe.snmprec
```

Sample output:

```
Capturing cisco-iosxe from 172.31.50.10 ...
  warning: cisco-envmon returned no objects
  wrote tests\fixtures\walks\cisco-iosxe.snmprec (1842 objects)
```

A group that returns nothing is reported but not fatal: sensors and
stackwise data do not exist on every platform.

### v2c

```powershell
uv run python backend/scripts/capture_snmp_walk.py --platform cisco-iosxe --v2c
```

### Per-VLAN tables

Cisco keeps bridge and MAC tables per VLAN. Capture one context at a time and
keep the default walk separate:

```powershell
uv run python backend/scripts/capture_snmp_walk.py --platform cisco-iosxe `
  --group bridge --context vlan-10
```

This writes `tests/fixtures/walks/cisco-iosxe--vlan-10.snmprec`. With `--v2c`
the script appends `@vlan-10` to the community; with SNMPv3 it sets the SNMP
context name. Use `--group` so a context capture walks only the relevant
subtree.

### Multiple lab devices

One profile covers a platform; one fixture covers a device. Capture as many
devices as you like without them overwriting each other:

1. Copy the example list and replace the documentation addresses:

   ```powershell
   Copy-Item deploy/lab/walks/devices.example.json .lab/walks-devices.json
   ```

   ```json
   {
     "devices": [
       { "name": "cisco-iosxe-c9300",    "platform": "cisco-iosxe", "host": "10.0.0.51" },
       { "name": "cisco-iosxe-csr1000v", "platform": "cisco-iosxe", "host": "10.0.0.52" }
     ]
   }
   ```

   `.lab/` is git-ignored, and the list holds no credentials. Every device uses
   the same read-only SNMPv3 user from `.env.lab`.

2. Capture all of them (or filter with `--device`):

   ```powershell
   uv run python backend/scripts/capture_snmp_walk.py --devices .lab/walks-devices.json
   uv run python backend/scripts/capture_snmp_walk.py --devices .lab/walks-devices.json --device cisco-iosxe-csr1000v
   ```

3. Fixtures are named after the device and record it in the header:

   ```
   tests/fixtures/walks/cisco-iosxe-c9300.snmprec
   tests/fixtures/walks/cisco-iosxe-csr1000v.snmprec
   tests/fixtures/walks/cisco-iosxe-c9300--vlan-10.snmprec
   ```

`--context` and `--group` apply to every selected device, so a per-VLAN pass
walks the same VLANs across the lab. A platform without a catalog fails before
any device is polled; add `deploy/lab/walks/<platform>.json` first (NX-OS needs
its own CPU and memory OIDs).

`--devices` cannot be combined with `--host`, `--name` or `--catalog`.

### Options

| Option | Meaning |
| --- | --- |
| `--platform` | Catalog name, also the default fixture name (default `cisco-iosxe`) |
| `--name` | Fixture label for one device; use it when capturing a second device of the same platform |
| `--devices` | JSON list of lab devices for a multi-device capture |
| `--device` | Capture only this name from `--devices` |
| `--catalog` | Alternative catalog JSON path |
| `--host` | Target address; defaults to `LAB_CISCO_HOST` |
| `--v2c` | Use SNMPv2c instead of SNMPv3 authPriv |
| `--context` | SNMP context, repeatable |
| `--group` | Restrict the capture to named catalog groups, repeatable |
| `--timeout`, `--retries` | Per-walk SNMP timeout and retries |
| `--out-dir` | Output directory (default `tests/fixtures/walks`) |

## Review before committing

The script never writes credentials, addresses or community strings into the
fixture. It does record whatever the device returns, so check `sysName`,
`sysDescr` and `ifAlias` values for internal hostnames or other data you do not
want in git. Fixtures are lab data, not production data.

Each `.snmprec` line is `OID|TAG|VALUE`. Octet strings that are not plain
printable ASCII are hex-encoded with the `4x` tag, so a device banner cannot
corrupt the file.

## Replay

`snmpsim` is a dev dependency (`uv sync --locked --group dev`), so CI can
replay the walks without extra setup. The harness test lives in
`tests/test_walk_replay.py`:

```powershell
uv run pytest tests/test_walk_replay.py -q
```

Profile tests will start an agent from a fixture and assert units and ranges
against it, for example that CPU and memory percentages stay between 0 and 100.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `LAB_CISCO_HOST is not set` | Add it to `.env.lab` or pass `--host` |
| `... is required; add it to .env.lab` | Missing SNMP user or passphrase |
| `walk returned no objects` | Wrong SNMP view or credentials |
| Timeouts | Raise `--timeout` / `--retries`; check ACLs for the poller address |
| A named group is always empty | Platform does not implement that MIB; expected |
| Context walk empty | Device lacks that SNMP context or `community@vlan` mapping |
