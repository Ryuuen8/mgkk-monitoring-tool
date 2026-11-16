# Cisco device hardening for monitoring

The tool never needs write access to a device. Apply these settings consistently
before pointing it at anything outside the lab.

## SNMPv3 authPriv (preferred)

Use a dedicated read-only view, authPriv security level, and a strong
authentication and privacy key. The tool supports SHA/SHA-256 authentication
and AES-128 privacy. Keep the passphrases only in the encrypted credential
profile, never in `profiles/` or git.

```cisco
snmp-server view MGKK-RO iso included
snmp-server view MGKK-RO internet included
snmp-server group MGKK-RO v3 priv read MGKK-RO
snmp-server user mgkk-ro MGKK-RO v3 auth sha <AUTH-PASSPHRASE> priv aes 128 <PRIV-PASSPHRASE>
```

Where the platform supports it, restrict the group or the management plane to
the monitoring server. Prefer a management ACL on the interface, VRF, or
control-plane policy:

```cisco
ip access-list standard MGKK-MGMT
 permit <MONITOR-SERVER-IP>
 deny   any log
```

Apply it to SNMP with `snmp-server group MGKK-RO v3 priv read MGKK-RO access
MGKK-MGMT` when supported, or to the management VRF/interface ACL. SNMPv2c with
a read-only community is acceptable only in the isolated lab; production uses
v3 authPriv.

Verify:

```cisco
show snmp user
show snmp group
show ip access-lists MGKK-MGMT
```

## Read-only SSH account

Give the monitoring account privilege level 1 and never enable it. The Cisco
SSH collector runs read-only `show` commands and does not send `enable`.

```cisco
username mgkk-ro privilege 1 secret <SSH-PASSWORD>
ip access-list standard MGKK-SSH
 permit <MONITOR-SERVER-IP>
 deny   any log
line vty 0 15
 transport input ssh
 access-class MGKK-SSH in
```

If you use TACACS+, map the monitoring account to a read-only command set
instead of a local privilege-1 user. Do not configure an `enable` password in
the tool, do not store one in a credential profile, and do not give the
monitoring account privilege 15. The tool has no enable step, so a device that
requires `enable` for `show` commands is misconfigured for monitoring. Check
that the account cannot escalate:

```cisco
show running-config | include ^username|^enable|^aaa
show users
enable
```

The last command must fail for the monitoring account.

## Optional checks

- Use SNMPv3 only for the monitoring host; block v1/v2c entirely outside the
  lab.
- Keep `transport input ssh` on VTY lines and disable Telnet.
- Set `logging host <MONITOR-SERVER-IP> transport udp port 5514` for syslog,
  restricted by the same management ACL.
- For RESTCONF, use HTTPS and restrict port 443 to the monitoring server.
  IOS-XE RESTCONF requires privilege 15, so the RESTCONF account is
  write-capable even though the collector only sends GETs. Prefer SNMP where
  it covers the data; if RESTCONF is enabled, treat that account as a
  privileged exception and never reuse it for SSH. NX-OS and newer platforms
  with per-user RBAC can use a read-only role instead.
- Rotate the credential-profile passphrases on the device and in the UI
  together; the UI never returns stored secrets.

## What the tool stores

| Item | Stored where |
|---|---|
| SNMP/SSH/RESTCONF secrets | Encrypted in PostgreSQL (`credential_profiles`), write-only in the API |
| Fernet key | Deployment `.env` / secret manager, never in git |
| Device names, IPs, OIDs, thresholds | PostgreSQL and version-controlled `profiles/` files |
| Audit trail | `audit_log`, admin-only, secrets filtered by key name |

See [Secrets and key rotation](./secrets.md) for the Fernet rotation procedure.
