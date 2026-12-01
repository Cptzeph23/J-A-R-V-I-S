#!/usr/bin/env bash
# Run the backend test suite with coverage. Requires DB_PASSWORD / REDIS_URL in the environment.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../backend"
exec ../.venv/bin/python -m pytest --cov "$@"
