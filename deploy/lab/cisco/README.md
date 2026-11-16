# Cisco IOS-XE lab node

This directory defines an optional Containerlab node for testing the `cisco`
collector and Cisco enterprise OIDs. Nothing here is required for the normal
Docker Compose stack.

> Cisco IOS-XE images are licensed. You must supply your own CSR1000v or
> Cat8000v image (for example built with
> [vrnetlab](https://github.com/hellt/vrnetlab)). Do not commit images,
> licenses, or real credentials.

## Prerequisites

- Docker with at least 4 GB free RAM and KVM acceleration if available.
- [Containerlab](https://containerlab.dev/) installed on the host.
- The compose lab stack running, because it creates the `mgkk-cisco-lab`
  network and attaches `poller-worker` to it:

  ```powershell
  docker compose --env-file .env.lab -f compose.yaml -f deploy/docker-compose.lab.yml up --build -d
  ```

## 1. Configure lab credentials

Add these values to `.env.lab` (see `.env.lab.example`):

| Variable | Purpose |
| --- | --- |
| `CISCO_IOSXE_IMAGE` | Licensed vrnetlab image, e.g. `vrnetlab/cisco_csr1000v:17.03.04` |
| `LAB_CISCO_HOST` | Management IP of the node, e.g. `172.31.50.10`; leave empty to skip the Cisco checks |
| `LAB_CISCO_RESTCONF_USER` | Local privilege-15 user for optional RESTCONF (IOS-XE requires privilege 15; reachability is limited by ACL) |
| `LAB_CISCO_RESTCONF_PASSWORD` | Password for that user |
| `LAB_CISCO_SSH_USER` | Read-only privilege-1 SSH user |
| `LAB_CISCO_SSH_PASSWORD` | Password for the read-only SSH user |
| `LAB_CISCO_SNMP_V3_USER` | SNMPv3 authPriv user (defaults to `LAB_SNMP_V3_USER`) |
| `LAB_SYSLOG_HOST` / `LAB_SYSLOG_PORT` | Lab syslog target (defaults `172.31.50.3:5514`) |
| `LAB_TRAP_HOST` | Lab SNMP trap target (default `172.31.50.2`) |
| `LAB_TRAP_SNMP_COMMUNITY` | v2c community for the trap listener; must match the `traps` service |

SNMPv3 reuses `LAB_SNMP_V3_AUTH_PASSPHRASE` and
`LAB_SNMP_V3_PRIV_PASSPHRASE`, so the poller credential profile can be shared
with the Linux `snmp-lab` target.

## 2. Render the startup configuration

```powershell
uv run python backend/scripts/render_cisco_lab_config.py
```

This writes the ignored `.lab/cisco-lab-startup.cfg` with the SNMPv3 authPriv
user, the read-only SSH user, the RESTCONF user, the management ACLs, the
syslog target, and the SNMP trap target. Keep it private.

## 3. Deploy the node

```powershell
containerlab deploy -t deploy/lab/cisco/cisco-iosxe.clab.yml
```

The topology attaches `cisco-iosxe` to `mgkk-cisco-lab` with the static
management address `172.31.50.10` (change `mgmt-ipv4` and `LAB_CISCO_HOST`
together if needed). With KVM the node boots in a few minutes; without KVM
expect a slow software-emulated boot.

The generated config enables:

- SNMPv3 `authPriv` (SHA-1 authentication, AES-128 privacy), read-only view,
  restricted to the lab management subnet.
- HTTPS RESTCONF on port 443 for the optional Cisco RESTCONF check. IOS-XE
  requires privilege 15 for RESTCONF, so that account can write; the HTTP
  server is ACL-restricted to the lab management subnet. Do not reuse it
  outside the isolated lab.
- SSH with a privilege-1 read-only user, restricted by ACL to the lab
  management subnet.
- Syslog to the lab receiver (`172.31.50.3:5514`) at notification severity.
- SNMP v2c linkDown/linkUp traps to the lab trap listener (`172.31.50.2:162`).

Check that events arrive:

```powershell
docker compose --env-file .env.lab -f compose.yaml -f deploy/docker-compose.lab.yml logs --tail 20 syslog traps
```

Shutting the CSR1000v management interface (or unplugging its lab link) should
produce a `SyslogLinkDown`/`TrapLinkDown` alert and a stored syslog event.
Stack and power trap handling only fires on platforms that send those traps;
validate the varbinds on the lab hardware before relying on them.

The CSR1000v is a router and has no switching VLANs, so it cannot verify
per-VLAN SNMP contexts (`community@vlan` or the SNMP context from
`docs/walk-capture.md`). Use a Catalyst or another switch platform for that
check.

Verify from the poller container:

```powershell
docker compose --env-file .env.lab -f compose.yaml -f deploy/docker-compose.lab.yml exec poller-worker python scripts/verify_lab.py
```

The script walks `CISCO-PROCESS-MIB` (`cpmCPUTotal1minRev`) over SNMPv3,
confirms `sysObjectID` is under the Cisco enterprise tree (`1.3.6.1.4.1.9`),
and reads the IOS-XE version over RESTCONF when
`LAB_CISCO_RESTCONF_USER`/`LAB_CISCO_RESTCONF_PASSWORD` are set. If the Cisco
node is not running, the check is reported as skipped unless
`LAB_CISCO_REQUIRED=true` is set.

## Teardown

```powershell
containerlab destroy -t deploy/lab/cisco/cisco-iosxe.clab.yml
```
