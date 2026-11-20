#!/bin/sh
# Restore into a disposable database without touching the configured live DB.
set -eu

if [ "$#" -ne 2 ]; then
    echo "usage: $0 BACKUP.dump restore_check_NAME" >&2
    exit 2
fi

backup=$1
restore_db=$2
case "$restore_db" in
    restore_check_[a-zA-Z0-9_]* ) ;;
    * ) echo "restore database name must start with restore_check_" >&2; exit 2 ;;
esac
if [ ! -r "$backup" ]; then
    echo "backup is not readable: $backup" >&2
    exit 2
fi

createdb --maintenance-db="${PGMAINTENANCE_DB:-postgres}" "$restore_db"
if ! pg_restore --exit-on-error --no-owner --no-acl --dbname="$restore_db" "$backup"; then
    dropdb --maintenance-db="${PGMAINTENANCE_DB:-postgres}" "$restore_db"
    exit 1
fi

psql --dbname="$restore_db" --set=ON_ERROR_STOP=1 \
    --command="SELECT current_database() AS restored_database, count(*) AS alembic_revisions FROM alembic_version;"
echo "restore verified in disposable database: $restore_db"
