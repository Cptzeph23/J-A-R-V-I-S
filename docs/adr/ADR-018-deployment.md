# ADR-018: Deployment, backup and rollback

Status: Proposed (default assumes a single VPS; confirm with the hosting answer, Q5)

## Decision
- One Linux host: nginx (TLS, static web client, SSE-safe proxy), gunicorn, Celery worker and beat under systemd, PostgreSQL 16 and Redis on loopback.
- Immutable releases in `releases/<UTC timestamp>`, each with its own virtualenv; `current` is an atomic symlink; secrets in `shared/jarvis.env` (mode 600), never in a release.
- Deploy gate: checksum, `check --deploy`, backup, migrate, switch, readiness (`/health/ready` must return 200 through the proxy-header path), automatic return to the previous release on failure.
- Migrations are forward-only. Rollback restores code, so each migration must work with the previous release.
- Backups: `pg_dump` custom format, encrypted with age to a public key held by the owner; the host cannot read old backups. SHA-256 checked before restore; restore never targets the live database name without an explicit override.
- Monitoring: `manage.py ops_report` exit code plus an external probe on `/health/ready`; no agent or SaaS dependency.

## Why
Single owner, low traffic, and a need for few moving parts that one person can recover at night. Managed platforms remove work but add cost and a vendor; the scripts are small enough to replace if that choice changes.

## Consequences
Loss of the age private key loses all backups. The host is a single point of failure (recovery is restore plus redeploy, not failover). Not verified on a real host at the time of writing.
