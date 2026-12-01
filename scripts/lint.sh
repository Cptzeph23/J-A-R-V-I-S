#!/usr/bin/env bash
# Lint, format-check and type-check the backend.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../backend"
../.venv/bin/ruff check .
../.venv/bin/ruff format --check .
../.venv/bin/mypy .
