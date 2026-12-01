#!/usr/bin/env bash
# Restore an encrypted backup into a database, then verify it.
#
#   AGE_IDENTITY_FILE=/safe/key.txt ./restore.sh <backup.dump.age> <target_db>
#
# The target database must not exist (it is created). The script refuses to restore over the
# configured live database name (DB_NAME, default "jarvis") unless ALLOW_LIVE_RESTORE=yes, which
# is only for disaster recovery when the live database is already lost.
# After restoring it prints row counts for the key tables and exits non-zero if the schema
# migration table is empty.
set -euo pipefail
umask 077

backup="${1:?usage: restore.sh <backup.dump.age> <target_db>}"
target="${2:?usage: restore.sh <backup.dump.age> <target_db>}"
: "${AGE_IDENTITY_FILE:?AGE_IDENTITY_FILE is required}"
DB_NAME="${DB_NAME:-jarvis}"
DB_USER="${DB_USER:-jarvis}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5432}"

if [ "$target" = "$DB_NAME" ] && [ "${ALLOW_LIVE_RESTORE:-no}" != "yes" ]; then
  echo "refusing to restore over the live database '$target' (set ALLOW_LIVE_RESTORE=yes)" >&2
  exit 2
fi
case "$target" in *[!a-zA-Z0-9_]*) echo "invalid database name" >&2; exit 2 ;; esac

if [ -f "$backup.sha256" ]; then
  (cd "$(dirname "$backup")" && sha256sum --check --status "$(basename "$backup").sha256") \
    || { echo "checksum mismatch: backup is corrupt or altered" >&2; exit 1; }
else
  echo "warning: no checksum file next to the backup" >&2
fi

psql_args=(--host "$DB_HOST" --port "$DB_PORT" --username "$DB_USER")
psql "${psql_args[@]}" --dbname postgres --set ON_ERROR_STOP=1 \
  --command "CREATE DATABASE \"$target\""

age --decrypt --identity "$AGE_IDENTITY_FILE" "$backup" \
  | pg_restore --no-owner --no-privileges --exit-on-error \
      "${psql_args[@]}" --dbname "$target"

migrations="$(psql "${psql_args[@]}" --dbname "$target" --tuples-only --no-align \
  --command "SELECT count(*) FROM django_migrations")"
[ "$migrations" -gt 0 ] || { echo "restored database has no migrations" >&2; exit 1; }

echo "restored into '$target' (django_migrations: $migrations). Row counts:"
for table in users transactions financial_accounts audit_log; do
  count="$(psql "${psql_args[@]}" --dbname "$target" --tuples-only --no-align \
    --command "SELECT count(*) FROM $table" 2>/dev/null || echo n/a)"
  printf '  %-20s %s\n' "$table" "$count"
done
