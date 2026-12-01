#!/usr/bin/env bash
# Encrypted logical backup of the JARVIS database.
#
#   BACKUP_DIR=/var/backups/jarvis BACKUP_AGE_RECIPIENT=age1... ./backup.sh
#
# Output: <BACKUP_DIR>/jarvis-<UTC timestamp>.dump.age and a matching .sha256 (of the encrypted
# file). The dump is created in pg_dump custom format and encrypted with age to a public key, so
# the server holds no key that can read old backups. Keep the private key off this machine.
# Database credentials come from the environment (PGPASSWORD or ~/.pgpass), never arguments.
set -euo pipefail
umask 077

: "${BACKUP_DIR:?BACKUP_DIR is required}"
: "${BACKUP_AGE_RECIPIENT:?BACKUP_AGE_RECIPIENT (an age public key) is required}"
DB_NAME="${DB_NAME:-jarvis}"
DB_USER="${DB_USER:-jarvis}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5432}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-30}"

for tool in pg_dump age sha256sum; do
  command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 2; }
done

mkdir -p "$BACKUP_DIR"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
out="$BACKUP_DIR/jarvis-$stamp.dump.age"
partial="$out.partial"
trap 'rm -f "$partial"' EXIT

pg_dump --format=custom --no-owner --no-privileges \
  --host "$DB_HOST" --port "$DB_PORT" --username "$DB_USER" "$DB_NAME" \
  | age --recipient "$BACKUP_AGE_RECIPIENT" --output "$partial"

# pipefail covers pg_dump failing; also refuse an empty file.
[ -s "$partial" ] || { echo "backup is empty" >&2; exit 1; }
mv "$partial" "$out"
(cd "$BACKUP_DIR" && sha256sum "$(basename "$out")" > "$(basename "$out").sha256")

# Retention: delete backups older than KEEP_DAYS, never the one just written.
find "$BACKUP_DIR" -maxdepth 1 -name 'jarvis-*.dump.age*' -mtime "+$KEEP_DAYS" \
  ! -name "$(basename "$out")*" -delete

echo "$out"
