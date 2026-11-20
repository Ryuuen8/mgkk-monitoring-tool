#!/bin/sh
set -eu

backup_dir=/backups
mkdir -p "$backup_dir"
interval=${BACKUP_INTERVAL_SECONDS:-86400}
retention_days=${BACKUP_RETENTION_DAYS:-14}

while :; do
    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    final="$backup_dir/${PGDATABASE}-${stamp}.dump"
    temporary="$final.partial"
    if pg_dump --format=custom --no-owner --no-acl --file="$temporary"; then
        mv "$temporary" "$final"
        find "$backup_dir" -type f -name "${PGDATABASE}-*.dump" -mtime "+$retention_days" -delete
        echo "backup complete: $final"
    else
        rm -f "$temporary"
        echo "backup failed for database $PGDATABASE" >&2
    fi
    sleep "$interval"
done
