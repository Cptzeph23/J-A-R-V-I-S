# Runbook: deploy and roll back

STATUS: scripts were exercised locally (see "What was verified"). They have not run on a real
VPS, behind nginx, or under systemd. Expect to fix small host differences on the first real deploy.

Target: one Linux VPS (systemd, nginx, PostgreSQL 16, Redis). This is the default; it changes if
the hosting decision (Q5) goes another way.

## One-time server setup
1. Packages: `nginx postgresql-16 redis-server python3 python3-venv age curl`.
2. User and layout:
   ```
   useradd --system --home /srv/jarvis --shell /usr/sbin/nologin jarvis
   install -d -o jarvis -g jarvis -m 750 /srv/jarvis /srv/jarvis/shared /srv/jarvis/releases
   install -d -o jarvis -g jarvis -m 700 /var/backups/jarvis
   ```
3. Database: create role `jarvis` and database `jarvis` (password auth on 127.0.0.1 only).
   Redis must listen on 127.0.0.1 only and require no external access.
4. `/srv/jarvis/shared/jarvis.env` from `infra/deploy/jarvis.env.example`, mode 600, owner jarvis.
   Generate `DJANGO_SECRET_KEY` with `openssl rand -base64 48`.
5. Backup key pair, created on your own computer (not the server):
   `age-keygen -o jarvis-backup.key`. Put only the printed public key in `BACKUP_AGE_RECIPIENT`.
   Store the private key offline in two places. Without it no backup can be read.
6. Install `infra/deploy/systemd/*.service` into `/etc/systemd/system/`, then
   `systemctl daemon-reload && systemctl enable jarvis-api jarvis-worker jarvis-beat`.
7. nginx: copy `infra/nginx/jarvis.conf` to `/etc/nginx/conf.d/`, replace the domain, obtain a
   certificate, `nginx -t`, reload.
8. Create the owner account: `manage.py create_owner --email you@example.com` (prompts for a password).
9. Schedule backups (root crontab or a systemd timer), running as `jarvis`:
   `17 2 * * *  . /srv/jarvis/shared/jarvis.env && /srv/jarvis/current/infra/backup/backup.sh`
   and copy `/var/backups/jarvis` off the host (the drill in `restore.md` proves the file works;
   a copy on the same disk does not survive losing the host).

## Deploy
On your computer (needs Node for the web build):
```
./scripts/build_release.sh dist        # makes dist/jarvis-<version>.tar.gz and .sha256
scp dist/jarvis-<version>.tar.gz* server:/tmp/
```
On the server, as `jarvis` (with sudo only for the restart command):
```
/srv/jarvis/current/infra/deploy/deploy.sh /tmp/jarvis-<version>.tar.gz
```
For the very first deploy there is no `current`; unpack the tarball's `infra/deploy/deploy.sh`
once and run it from there. The script: verifies the checksum, unpacks, builds a virtualenv,
runs `check --deploy`, takes a backup (not on the first deploy), migrates, switches `current`,
restarts, waits for `/api/v1/health/ready` to return 200, and keeps the 5 newest releases.
If readiness fails it restores the previous release and reports whether it came back.

The `jarvis` user needs permission to restart its three units; grant exactly that in sudoers and
set `RESTART_CMD="sudo systemctl restart jarvis-api jarvis-worker jarvis-beat"`.

## Roll back
`infra/deploy/rollback.sh` returns to the previous good release; `rollback.sh <version>` picks one.
It changes code only. **It does not undo migrations.** Therefore every migration must work with
the previous release's code (add columns as nullable or with defaults; drop or rename in a later
release, after the code that used them is gone). If a migration was destructive and the data must
come back, use `restore.md`, which loses writes made since the backup.

## Verify after deploy
- `curl -s https://<domain>/api/v1/health/ready` returns `{"status":"ok",...}`.
- `curl -sI https://<domain>/` shows CSP, HSTS, nosniff; `/api/v1/` responses carry HSTS from Django.
- Log in on the web client; open the dashboard; start an assistant workflow and watch the stream
  complete (this exercises nginx SSE settings: it must not buffer).
- `manage.py ops_report` exits 0 (see `infra/monitoring/README.md`).

## What was verified (local drill, 2026-11-30)
- backup, then restore of a 51k-transaction database: row counts and the transaction sum matched, no migrations pending, the audit table's append-only trigger still blocked updates.
- checksum mismatch aborts a restore and a deploy; restoring over the live database name is refused.
- deploy with backup and migrations; a release that fails readiness is rolled back automatically and the previous release serves again; `rollback.sh` picks the previous good release (a failed release is kept as `<version>.failed` and never selected).
- `bash -n` and shellcheck 0.11 are clean on all scripts; `systemd-analyze verify` reports only that the install paths do not exist on this machine.

## Not verified
nginx configuration (`nginx -t` never run), TLS issuance, the units under a real systemd, sudoers
restart permission, a deploy on a different Linux distribution, behaviour of the web client
behind real nginx.
