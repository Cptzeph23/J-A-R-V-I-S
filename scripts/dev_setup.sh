#!/usr/bin/env bash
# Local development bootstrap: venv, dependencies, and a reminder of required services.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r backend/requirements/dev.txt
.venv/bin/pip check

cat <<'EOF'

Next steps:
  1. Start PostgreSQL and Redis locally.
  2. Create the role and database, for example:
       sudo -u postgres psql -c "CREATE ROLE jarvis LOGIN PASSWORD '<choose>' CREATEDB;"
       sudo -u postgres createdb -O jarvis jarvis
  3. Export the settings the app reads (see backend/.env.example):
       export DB_PASSWORD='<choose>'
       export REDIS_URL='redis://127.0.0.1:6379/0'
  4. Run: make check
EOF
