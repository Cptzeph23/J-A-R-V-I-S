#!/usr/bin/env bash
# Deploy a release tarball (from scripts/build_release.sh) on the server.
#
#   ./deploy.sh /path/to/jarvis-<version>.tar.gz
#
# Layout under JARVIS_ROOT (default /srv/jarvis):
#   releases/<version>/   one directory per release (code, virtualenv, built web client)
#   current -> releases/<version>   the live release (atomic symlink switch)
#   shared/jarvis.env     secrets and settings, mode 600, never in a release
#
# Steps: verify checksum, unpack, build virtualenv, check settings, take a backup, migrate,
# switch the symlink, restart, wait for readiness. If readiness fails the previous release is
# restored automatically. Migrations are forward-only: an automatic rollback restores code, not
# schema, so every migration must be backwards compatible with the previous release (see
# docs/runbooks/deploy.md).
#
# Overrides (also used to test this script without root): JARVIS_ROOT, PYTHON, RESTART_CMD,
# HEALTH_URL, HEALTH_TRIES, BACKUP_CMD, SKIP_BACKUP=yes (refused unless JARVIS_ALLOW_NO_BACKUP=yes).
set -euo pipefail
umask 027

tarball="${1:?usage: deploy.sh <release.tar.gz>}"
ROOT="${JARVIS_ROOT:-/srv/jarvis}"
PYTHON="${PYTHON:-python3}"
RESTART_CMD="${RESTART_CMD:-systemctl restart jarvis-api jarvis-worker jarvis-beat}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000/api/v1/health/ready}"
HEALTH_TRIES="${HEALTH_TRIES:-20}"
BACKUP_CMD="${BACKUP_CMD:-$ROOT/current/infra/backup/backup.sh}"
ENV_FILE="$ROOT/shared/jarvis.env"

log() { printf '[deploy %s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { log "ERROR: $*"; exit 1; }

[ -f "$tarball" ] || die "release file not found: $tarball"
[ -f "$ENV_FILE" ] || die "missing $ENV_FILE"
perm="$(stat -c %a "$ENV_FILE")"
case "$perm" in 600|640|400) ;; *) die "$ENV_FILE must not be world-readable (mode is $perm)";; esac

if [ -f "$tarball.sha256" ]; then
  (cd "$(dirname "$tarball")" && sha256sum --check --status "$(basename "$tarball").sha256") \
    || die "checksum mismatch for $tarball"
else
  die "no checksum file next to the release"
fi

previous=""
[ -L "$ROOT/current" ] && previous="$(readlink -f "$ROOT/current")"

stage="$(mktemp -d "$ROOT/.unpack.XXXXXX")"
release=""
switched=no
# Anything that fails before the symlink switch leaves no half-built release behind.
cleanup() {
  rm -rf "$stage"
  if [ "$switched" = no ] && [ -n "$release" ]; then rm -rf "$release"; fi
}
trap cleanup EXIT
tar -C "$stage" -xzf "$tarball"
version="$(cat "$stage/release/VERSION")"
[ ! -e "$ROOT/releases/$version" ] || die "release $version already exists"
mkdir -p "$ROOT/releases"
release="$ROOT/releases/$version"
mv "$stage/release" "$release"
log "unpacked $version"

log "building virtualenv"
"$PYTHON" -m venv "$release/venv"
"$release/venv/bin/pip" install --quiet --no-cache-dir -r "$release/backend/requirements/prod.txt"

# shellcheck source=/dev/null
run_manage() {
  (cd "$release/backend" && set -a && . "$ENV_FILE" && set +a \
    && "$release/venv/bin/python" manage.py "$@")
}

log "checking settings"
run_manage check --deploy --fail-level WARNING

if [ -n "$previous" ]; then
  if [ "${SKIP_BACKUP:-no}" = "yes" ] && [ "${JARVIS_ALLOW_NO_BACKUP:-no}" != "yes" ]; then
    die "SKIP_BACKUP needs JARVIS_ALLOW_NO_BACKUP=yes"
  fi
  if [ "${SKIP_BACKUP:-no}" != "yes" ]; then
    log "backup before migrating"
    # shellcheck source=/dev/null
    (set -a && . "$ENV_FILE" && set +a && $BACKUP_CMD) || die "backup failed; nothing changed"
  fi
fi

log "migrating"
run_manage migrate --noinput

log "switching current -> $version"
ln -sfn "$release" "$ROOT/current.new"
mv -T "$ROOT/current.new" "$ROOT/current"
switched=yes

log "restarting"
$RESTART_CMD

wait_ready() {
  for _ in $(seq 1 "$HEALTH_TRIES"); do
    if [ "$(curl --silent --output /dev/null --write-out '%{http_code}' --max-time 3 \
        --header 'X-Forwarded-Proto: https' "$HEALTH_URL")" = "200" ]; then return 0; fi
    sleep 1
  done
  return 1
}

if ! wait_ready; then
  log "readiness check failed"
  # Keep the failed release for inspection, out of the way of rollback.sh and retention.
  if [ -n "$previous" ]; then
    log "restoring previous release $(basename "$previous")"
    ln -sfn "$previous" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
    $RESTART_CMD || true
    mv "$release" "$release.failed"
    if wait_ready; then
      die "deploy of $version failed; previous release is serving again (schema was not reverted)"
    fi
    die "deploy of $version failed AND the previous release is not ready: see docs/runbooks/incident.md"
  fi
  die "first deploy of $version failed; nothing to roll back to"
fi

log "ready. keeping the 5 newest releases"
# Release names are UTC timestamps, so name order is chronological.
find "$ROOT/releases" -mindepth 1 -maxdepth 1 -type d ! -name '*.failed' | sort | head -n -5 \
  | xargs -r rm -rf
find "$ROOT/releases" -mindepth 1 -maxdepth 1 -type d -name '*.failed' | sort | head -n -1 \
  | xargs -r rm -rf
log "deployed $version"
