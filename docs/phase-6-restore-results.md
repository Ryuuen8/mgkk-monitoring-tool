# Phase 6 PostgreSQL restore result

Run against the local Docker Compose lab on 2026-11-20 UTC.

```text
backup complete: /backups/mgkk-20261120T044650Z.dump
restored_database   | alembic_revisions
restore_check_phase6 | 1
restore verified in disposable database: restore_check_phase6
```

The automated backup service produced a 150,581-byte custom-format dump. The
restore script loaded it into `restore_check_phase6` and verified that the
Alembic revision table was present. This was a same-host lab restore; copy
backups off-host for disaster recovery.
