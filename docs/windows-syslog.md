# Windows Event Log forwarding (optional)

Windows does not ship a syslog client, so a PC that should send events to the
MGKK syslog receiver needs a small forwarder. This directory contains a
PowerShell forwarder and an installer that registers it as a scheduled task. It
is optional and unrelated to the CPU-temperature exporter.

Flow:

```
Windows System / Application logs
  └─ scheduled task every 5 minutes
       └─ windows-eventlog-syslog.ps1 (Warnings, Errors, Critical)
            └─ UDP 127.0.0.1:5514
                 └─ syslog container -> PostgreSQL syslog_events + alerts
```

## What is forwarded

Only events with level **Critical (1)**, **Error (2)** or **Warning (3)** are
sent; informational and verbose events are ignored. They are formatted as
RFC 5424 syslog with facility `local0`, so the receiver's default
`SYSLOG_MIN_SEVERITY=5` stores all of them:

| Windows level | Syslog severity | PRI |
|---|---|---|
| Critical | 2 (critical) | 130 |
| Error | 3 (error) | 131 |
| Warning | 4 (warning) | 132 |

The message text includes the log name, event ID, provider, level, and the
event message (trimmed to 4000 characters).

## Install

No elevation is required: the task runs as the signed-in user, reads only
System/Application logs, and sends outbound UDP.

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows-syslog\install.ps1
```

The installer registers **MGKK Windows Event Log Syslog** with a logon trigger
and a 5-minute repetition, starts it once, and writes its state and log to
`%LOCALAPPDATA%\MGKK-Syslog`. Use `-Server` and `-Port` if the receiver is not
on the default `127.0.0.1:5514`, and `-IntervalMinutes` to change the cadence:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows-syslog\install.ps1 -Server 172.20.201.70 -IntervalMinutes 10
```

To remove it:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows-syslog\install.ps1 -Remove
```

Run the forwarder by hand to preview without sending (state is not updated):

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows-syslog\windows-eventlog-syslog.ps1 -DryRun
```

## Device matching

The receiver matches events by source IP, then by syslog hostname against the
device name, `hostname`, or SNMP system name (`sysName`). This matters when the
forwarder uses loopback: Docker rewrites the source address to its gateway, so
matching falls back to the hostname. With the PC's SNMP system name populated
(`MGKKPC-01` for PC12), events are attached to the right device.

Check the result under **Alerts Center > Syslog**, or query the API:

```powershell
docker exec mgkk-monitoring-tool-postgres-1 psql -U mgkk -d mgkk `
  -c "select occurred_at, severity, hostname, device_id, left(message, 80) from syslog_events order by id desc limit 10;"
```

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| No new events in the Syslog tab | Run the forwarder manually; check `%LOCALAPPDATA%\MGKK-Syslog\forwarder.log`. Windows may simply have produced no warnings. |
| `Sent 0 event(s)` every run | Normal when nothing at Warning/Error/Critical level occurred. |
| Events appear with no device | The hostname did not match any device name/`hostname`/SNMP system name, and the source IP is the Docker gateway. Add the hostname or SNMP system name to the device. |
| Older events are re-sent | Delete `%LOCALAPPDATA%\MGKK-Syslog\state.json` only to deliberately replay the lookback window; the script already converts the filter time to local time to avoid duplicates. |
| Task does not run | `Get-ScheduledTaskInfo -TaskName "MGKK Windows Event Log Syslog"` shows the last result. The task requires the user to be signed in because it runs interactively. |

The forwarder only reads logs; it never changes system state.
