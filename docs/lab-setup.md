# Isolated Phase 0 network lab

The optional lab override adds a Debian `snmpd` target, a RouterOS CHR
virtual machine, and an optional Cisco IOS-XE node managed by Containerlab.
The CHR image is a community QEMU wrapper, not an official MikroTik container
image; review and pin the image before using it in a controlled environment.
The Cisco image is licensed and must be supplied by you (see
`deploy/lab/cisco/README.md`). The poller joins an isolated Docker bridge for
these targets and retains `NET_RAW` for ICMP. Do not attach production devices
or credentials to this lab.

## Start the lab

1. Copy `.env.lab.example` to `.env.lab` and replace every placeholder with
   unique, lab-only values. Use alphanumeric characters and `._+-` in
   passphrases so they work in the generated SNMP configuration. Keep the
   subnet consistent with the poller's lab bridge; use a subnet that does not
   overlap your local or Docker networks.
2. Start the stack and lab targets:

   ```powershell
   docker compose --env-file .env.lab -f compose.yaml -f deploy/docker-compose.lab.yml up --build -d
   ```

   To test email or Telegram notifications, also pass the base env file so the
   SMTP and Telegram values apply (later files win):

   ```powershell
   docker compose --env-file .env --env-file .env.lab -f compose.yaml -f deploy/docker-compose.lab.yml up --build -d
   ```

   The RouterOS image runs CHR under QEMU. Initial boot can take several
   minutes without hardware virtualization. WebFig is bound to
   `http://localhost:8080`; HTTPS REST is bound to `https://localhost:8443`.
   The SNMP target is not published to the host and is reachable only from the
   lab network.

3. Generate the RouterOS setup commands:

   ```powershell
   uv run python backend/scripts/render_routeros_lab_setup.py
   ```

   Open the ignored, local-only `.lab/routeros-readonly-setup.rsc` file and
   paste its contents into the CHR terminal in WebFig. It creates a
   `group=read` monitoring user limited to the poller subnet, enables
   `www-ssl` with a self-signed lab certificate, removes the default `public`
   SNMP community, and adds a read-only community limited to that subnet.
   The generated file contains credentials; keep it private and remove it
   after applying the configuration.

4. Run all connectivity checks from the same container that polls devices:

   ```powershell
   docker compose --env-file .env.lab -f compose.yaml -f deploy/docker-compose.lab.yml exec poller-worker python scripts/verify_lab.py
   ```

   The script checks three ICMP probes, an SNMPv2c walk, an SNMPv3 authPriv
   walk, an authenticated RouterOS REST request, and (when `LAB_CISCO_HOST`
   is set) the Cisco `sysObjectID`, a CISCO-PROCESS-MIB walk, a RESTCONF
   version read, and an SSH login that must report privilege level 1. Set
   `LAB_CISCO_SSH_USER`/`LAB_CISCO_SSH_PASSWORD` for the read-only SSH check;
   RESTCONF needs `LAB_CISCO_RESTCONF_USER`/`LAB_CISCO_RESTCONF_PASSWORD`. It exits non-zero and reports the failing check if any target is
   unreachable or credentials do not work. The Cisco block is reported as
   skipped when no host is configured; set `LAB_CISCO_REQUIRED=true` to make
   it fatal. Set `LAB_SNMP_REQUIRED=false` or `LAB_ROUTEROS_REQUIRED=false`
   to skip those targets when they are not part of your lab.

The `snmp-lab` agent restricts its v2c community to the poller subnet and
requires SNMPv3 authPriv for its v3 user. It exposes only the system MIB view
for these checks. RouterOS API/TLS and SNMP access are restricted to the lab
subnet; host-published management ports are bound to loopback only.

## Optional Cisco IOS-XE node

1. Add the `CISCO_*` values from `.env.lab.example` and set
   `CISCO_IOSXE_IMAGE` to a licensed vrnetlab image. Also set
   `LAB_TRAP_SNMP_COMMUNITY` to a random lab-only community; it must match the
   `traps` service.
2. Render the startup configuration:

   ```powershell
   uv run python backend/scripts/render_cisco_lab_config.py
   ```

   The rendered file also points syslog at `LAB_SYSLOG_HOST:LAB_SYSLOG_PORT`
   and SNMP v2c traps at `LAB_TRAP_HOST`. The lab override runs the syslog
   receiver at `172.31.50.3` and the minimal trap listener at `172.31.50.2` on
   `mgkk-cisco-lab`.

3. Deploy the Containerlab node while the compose lab is running:

   ```powershell
   containerlab deploy -t deploy/lab/cisco/cisco-iosxe.clab.yml
   ```

   The node joins the `mgkk-cisco-lab` Docker network (created by the compose
   override) at `172.31.50.10`, with SNMPv3 authPriv and HTTPS RESTCONF
   enabled. See `deploy/lab/cisco/README.md` for licensing, interface and
   teardown details. Destroy it with
   `containerlab destroy -t deploy/lab/cisco/cisco-iosxe.clab.yml`.

4. Record the walk used by the profile tests:

   ```powershell
   uv run python backend/scripts/capture_snmp_walk.py --platform cisco-iosxe
   ```

   See `docs/walk-capture.md` for per-VLAN contexts, v2c and the review
   checklist before committing the fixture.

## Stop and reset

```powershell
docker compose --env-file .env.lab -f compose.yaml -f deploy/docker-compose.lab.yml down
```

CHR state is kept under the ignored `.lab/routeros` directory. Remove that
specific directory if you want to reset the virtual router; keep `.env.lab`
and the generated setup file private.
