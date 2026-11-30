#!/usr/bin/env bash
# Build a release tarball: backend code, requirements, built web client, infra.
#   ./scripts/build_release.sh [output_dir]     (run from the repository root)
# The web client is built here, not on the server, so the server needs no Node toolchain.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/dist}"
version="$(date -u +%Y%m%d%H%M%S)"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT

if [ "${SKIP_WEB_BUILD:-no}" != "yes" ]; then
  (cd "$root/web" && npm ci --no-audit --no-fund && npm run build)
fi
[ -d "$root/web/dist" ] || { echo "web/dist is missing" >&2; exit 1; }
mkdir -p "$stage/release/backend" "$stage/release/web" "$out"
tar -C "$root/backend" --exclude='__pycache__' --exclude='.pytest_cache' --exclude='.mypy_cache' \
  --exclude='tests' --exclude='dump.rdb' --exclude='.env' -cf - . \
  | tar -C "$stage/release/backend" -xf -
cp -r "$root/web/dist" "$stage/release/web/dist"
cp -r "$root/infra" "$stage/release/infra"
echo "$version" > "$stage/release/VERSION"
tar -C "$stage" -czf "$out/jarvis-$version.tar.gz" release
(cd "$out" && sha256sum "jarvis-$version.tar.gz" > "jarvis-$version.tar.gz.sha256")
echo "$out/jarvis-$version.tar.gz"
