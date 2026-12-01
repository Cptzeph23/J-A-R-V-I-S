# Monitoring

Single-owner system, so monitoring is deliberately small: one command, one uptime probe, logs.

## 1. `manage.py ops_report` (every 5 minutes)
Exit code 0 means healthy, 1 means at least one check failed. `--json` for machines.

| Check | Fails when | Usual cause |
|---|---|---|
| queue_depth | Celery queue > 100 | worker down or stuck |
| stuck_workflows | workflow running/planning > 10 min without progress | worker down, provider outage |
| social_posts_stuck | post queued/publishing > 5 min | worker down |
| social_posts_uncertain | post uncertain > 15 min | reconciler not running, Facebook unreachable |
| stuck_notifications | delivery queued or retrying > 10 min overdue | push provider outage, worker down |
| stale_syncs | connected mail/calendar not synced for 6 h | provider outage, beat down |
| integrations_needing_reconnect | any integration in `reauth_required` | grant expired or revoked: reconnect in Settings |
| backup_age | newest backup older than 36 h, missing, or `BACKUP_DIR` unset | cron not running, disk full |

Run it from cron as the `jarvis` user and alert on a non-zero exit. A free uptime service
(or a second machine) can call `https://<domain>/api/v1/health/ready` every minute: 200 means
database and Redis are reachable, 503 names which one is not. The thresholds live in
`backend/apps/common/ops.py`.

```
*/5 * * * *  . /srv/jarvis/shared/jarvis.env && cd /srv/jarvis/current/backend && \
  /srv/jarvis/current/venv/bin/python manage.py ops_report >/dev/null || \
  curl -fsS --data "JARVIS ops_report failing on $(hostname)" https://ntfy.example/your-topic
```
(replace the notification line with whatever alert channel you use; none is configured.)

## 2. Logs
Structured JSON to journald (`LOG_JSON=true`). Every request has a `request_id`, echoed in the
error envelope. Logs contain no message bodies, tokens, phone numbers or amounts by design
(threats T02 and T21; `apps/common/tests/test_logging.py` covers the scrubber). `journalctl -u jarvis-api -g request_id=<id>`.

## 3. Not included
Error tracking (for example Sentry) is not installed. Adding it needs a version check and
PII scrubbing configured before first use; the default SDK behaviour would capture request data.
Metrics dashboards, tracing and log shipping are also not set up. Say if you want any of them.
