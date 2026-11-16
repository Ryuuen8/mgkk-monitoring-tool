# Cisco per-platform OID table

The profiles under `profiles/cisco-*.yaml` inherit `generic-snmp`, so system,
IF-MIB, EtherLike-MIB, LLDP, and BRIDGE data use the same OIDs on every vendor.
Only the rows below differ per platform. Keep this table in sync with the YAML.

| What | Platform | MIB / object | OID | Status |
| --- | --- | --- | --- | --- |
| Identity | IOS / IOS-XE | SNMPv2-MIB `sysDescr` | `1.3.6.1.2.1.1.1.0` | Replay fixture |
| Identity | IOS / IOS-XE | SNMPv2-MIB `sysObjectID` | `1.3.6.1.2.1.1.2.0` | Replay fixture |
| CPU, 5 min | IOS / IOS-XE | CISCO-PROCESS-MIB `cpmCPUTotal5minRev` | `1.3.6.1.4.1.9.9.109.1.1.1.1.8` | MIB definition only |
| CPU | NX-OS | CISCO-SYSTEM-EXT-MIB `cseSysCPUUtilization` | `1.3.6.1.4.1.9.9.305.1.1.1` | MIB definition only |
| Memory used | IOS / IOS-XE | CISCO-MEMORY-POOL-MIB `ciscoMemoryPoolUsed` | `1.3.6.1.4.1.9.9.48.1.1.1.5` | Replay fixture |
| Memory free | IOS / IOS-XE | CISCO-MEMORY-POOL-MIB `ciscoMemoryPoolFree` | `1.3.6.1.4.1.9.9.48.1.1.1.6` | Replay fixture |
| Memory used | NX-OS | CISCO-ENHANCED-MEMPOOL-MIB `cempMemPoolHCUsed` | `1.3.6.1.4.1.9.9.221.1.1.1.1.18` | MIB definition only |
| Memory free | NX-OS | CISCO-ENHANCED-MEMPOOL-MIB `cempMemPoolHCFree` | `1.3.6.1.4.1.9.9.221.1.1.1.1.20` | MIB definition only |
| Memory fallback | Any Cisco | CISCO-MEMORY-POOL-MIB used/free | `.48.1.1.1.5`, `.48.1.1.1.6` | Replay fixture |
| Temperature | IOS / IOS-XE | CISCO-ENVMON-MIB `ciscoEnvMonTemperatureValue` (rev 1) | `1.3.6.1.4.1.9.9.13.1.3.1.7` | Replay fixture |
| Fan state | IOS / IOS-XE | CISCO-ENVMON-MIB `ciscoEnvMonFanState` | `1.3.6.1.4.1.9.9.13.1.4.1.3` | Replay fixture |
| Power supply state | IOS / IOS-XE | CISCO-ENVMON-MIB `ciscoEnvMonSupplyState` | `1.3.6.1.4.1.9.9.13.1.5.1.3` | Replay fixture |
| Power redundancy / FRU power | IOS-XE, NX-OS | CISCO-ENTITY-FRU-CONTROL-MIB `cefcFRUPowerOperStatus` | `1.3.6.1.4.1.9.9.117.1.1.2.1.2` | MIB definition only |
| Stack member role | Catalyst stacks | CISCO-STACKWISE-MIB `cswSwitchRole` | `1.3.6.1.4.1.9.9.500.1.2.1.1.3` | Replay fixture |
| Stack member state | Catalyst stacks | CISCO-STACKWISE-MIB `cswSwitchState` | `1.3.6.1.4.1.9.9.500.1.2.1.1.6` | Replay fixture |

## Verified against a real device

None of the Cisco rows has been confirmed against a live lab device or a real
captured walk yet. The repository fixtures
(`tests/fixtures/walks/cisco-iosxe.snmprec`) are reconstructed schema samples:
they prove the profile engine, labels, units, and parser ranges, not that a
specific platform answers with those values. Standard MIB-2, IF-MIB,
EtherLike-MIB, HOST-RESOURCES-MIB, and LLDP OIDs are exercised by the
`synthetic.snmprec` and `generic-snmp.snmprec` replay tests.

When a lab device is available, capture a walk with
`backend/scripts/capture_snmp_walk.py` and record the result here. Treat any OID
that returns `noSuchObject`/`noSuchInstance` on the target platform as a profile
bug, not as a reason to widen a walk.

## Known platform gaps

- CISCO-ENVMON-MIB is absent on some newer IOS-XE and most NX-OS platforms.
  Those need ENTITY-SENSOR-MIB or CISCO-ENTITY-FRU-CONTROL-MIB rows; adding them
  is a profile change, not a collector change.
- CISCO-MEMORY-POOL-MIB may contain several pools (for example processor and
  I/O). The profile sums all rows, while `show memory statistics` reports them
  separately.
- NX-OS does not implement CISCO-STACKWISE-MIB; stack data there comes from
  vPC/device inventory, not this table.
- The `cefcFRUPowerOperStatus` mapping uses value `2` as "on/normal". Other
  values (for example `3` for off) are deliberately treated as a failed
  redundancy state.
