#!/usr/bin/env bash
# Point `current` at an earlier release and restart. Code only: it does not undo migrations.
#
#   ./rollback.sh              roll back to the release before the current one
#   ./rollback.sh <version>    roll back to a named release under releases/
#
# Overrides: JARVIS_ROOT, RESTART_CMD, HEALTH_URL, HEALTH_TRIES.
set -euo pipefail

ROOT="${JARVIS_ROOT:-/srv/jarvis}"
RESTART_CMD="${RESTART_CMD:-systemctl restart jarvis-api jarvis-worker jarvis-beat}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000/api/v1/health/ready}"
HEALTH_TRIES="${HEALTH_TRIES:-20}"

current="$(readlink -f "$ROOT/current")"
if [ -n "${1:-}" ]; then
  case "$1" in */*|.*) echo "invalid release name" >&2; exit 2;; esac
  target="$ROOT/releases/$1"
else
  # Release names are UTC timestamps: take the newest good release older than the current one.
  target="$(find "$ROOT/releases" -mindepth 1 -maxdepth 1 -type d ! -name '*.failed' | sort \
    | awk -v cur="$current" '$0 < cur { last = $0 } END { print last }')"
fi
[ -n "$target" ] && [ -d "$target" ] || { echo "no release to roll back to" >&2; exit 1; }
[ "$(readlink -f "$target")" != "$current" ] || { echo "already on that release" >&2; exit 1; }

echo "rolling back $(basename "$current") -> $(basename "$target")"
ln -sfn "$target" "$ROOT/current.new"
mv -T "$ROOT/current.new" "$ROOT/current"
$RESTART_CMD

for _ in $(seq 1 "$HEALTH_TRIES"); do
  if [ "$(curl --silent --output /dev/null --write-out '%{http_code}' --max-time 3 \
      --header 'X-Forwarded-Proto: https' "$HEALTH_URL")" = "200" ]; then
    echo "rolled back; service is ready"
    exit 0
  fi
  sleep 1
done
echo "rolled back but the readiness check failed; see docs/runbooks/incident.md" >&2
exit 1
