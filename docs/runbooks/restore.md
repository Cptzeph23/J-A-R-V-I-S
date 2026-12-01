# Runbook: restore from backup

Backups are `pg_dump` custom-format files encrypted with `age` to your public key
(`jarvis-<UTC>.dump.age` plus `.sha256`). RPO is the age of the newest copy you have off the
host (daily by default). RTO was not measured on real infrastructure; the local drill restored
51k transactions in about 1 second, so time is dominated by getting the file and the key.

## Drill (do this on a schedule, and after any change to backup.sh)
Run on a machine that has `age`, `psql`, `pg_restore` and your private key:
```
export PGPASSWORD=... DB_HOST=127.0.0.1 DB_USER=jarvis AGE_IDENTITY_FILE=/safe/jarvis-backup.key
infra/backup/restore.sh /path/jarvis-<UTC>.dump.age jarvis_drill
```
Pass if: it prints row counts that look right for `users`, `transactions`, `financial_accounts`,
`audit_log`; and from `backend/`, `DB_NAME=jarvis_drill python manage.py migrate --check` reports
nothing pending. Then `DROP DATABASE jarvis_drill`.

## Real recovery
1. Stop writers: `systemctl stop jarvis-api jarvis-worker jarvis-beat`.
2. Keep the damaged database for evidence: `ALTER DATABASE jarvis RENAME TO jarvis_damaged`
   (or drop it if disk is short and you accept the loss).
3. `ALLOW_LIVE_RESTORE=yes AGE_IDENTITY_FILE=... infra/backup/restore.sh <backup> jarvis`.
4. If the code is newer than the backup, run `manage.py migrate`. If older, deploy the matching release.
5. Start the services; check `/api/v1/health/ready`; run `manage.py ops_report`.
6. Data written after the backup is lost. Mail and calendar are re-synced from the provider on the
   next sync; phone records come back when the app next uploads; bank/M-PESA data re-enters via
   re-import (duplicates are rejected by fingerprint). Pending approvals and queued social posts
   created after the backup are gone: check Facebook before re-posting anything.
7. Rotate any secret that might have been exposed in the incident.

## Secrets are not in the backup
`jarvis.env` (including `FIELD_ENCRYPTION_KEYS`) is separate. Sealed OAuth tokens in a restored
database are unreadable without the same keys: keep the env file in your password manager. If the
keys are lost, reconnect Google and Facebook; nothing else is affected.
