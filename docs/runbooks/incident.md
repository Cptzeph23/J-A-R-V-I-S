# Runbook: incidents

Start with `manage.py ops_report` and `journalctl -u jarvis-api -u jarvis-worker -u jarvis-beat -n 200`.
Every log line carries a `request_id`; the same id is in the error envelope the client saw.

| Symptom | First checks | Action |
|---|---|---|
| API 503 on `/health/ready` | `checks` in the body: database or redis | Start the failed service; the API recovers without restart |
| Everything 5xx after deploy | release name in `readlink /srv/jarvis/current` | `deploy/rollback.sh`; read the `.failed` release logs |
| Worker not draining | `ops_report` queue depth; `systemctl status jarvis-worker` | Restart worker; tasks are idempotent and re-run safely |
| Social post `uncertain` | Page on Facebook | Do not re-post by hand. The reconciler resolves it within ~10 minutes; if it ends `failed not_found_on_page`, re-queue deliberately |
| Wrong or unexpected post/action | Audit log for the actor and approval id | Revoke the device (Settings), remove the `social.write`/`*.write` permission, then investigate |
| Suspected stolen device | Devices list | Revoke it (ends its refresh tokens). There is no password-change endpoint: if the password may be known, run `manage.py changepassword <email>` and then revoke every device, because changing the password does not revoke sessions |
| Lost authenticator | Do you still have a recovery code? | Sign in with a recovery code, then Settings: turn two-factor off and enrol again. With no code left, run `manage.py reset_mfa --email <email> --yes` on the server: it removes the factor, signs out every device and writes an `auth.mfa_reset` audit entry. Sign in with the password and enrol again |
| Repeated `auth.mfa_failed` or `auth.mfa_locked` in the audit log | Source IPs, time pattern | Someone has the password. Change it (`manage.py changepassword <email>`), revoke every device, keep TOTP on. The lockout clears itself after 15 minutes |
| Suspected leaked secret | `jarvis.env`, provider consoles | Rotate: `DJANGO_SECRET_KEY` and `JWT_SIGNING_KEY` log everyone out; Google/Meta/Anthropic keys in their consoles; `FIELD_ENCRYPTION_KEYS` add a new first key (old stays as decrypt-only until tokens are re-sealed) |
| LLM cost spike | agent daily token cap, usage per workflow | Set `AGENT_LLM_PROVIDER=none` and restart the API: the assistant degrades to refusing runs; nothing else is affected |
| Disk full | `df`, backup dir, journald | Prune old backups (after confirming an off-host copy), `journalctl --vacuum-size=200M` |

Kill switches (all take effect on restart): `AGENT_LLM_PROVIDER=none` stops model calls;
removing a permission in Settings disables that tool class immediately without a restart;
`systemctl stop jarvis-worker` stops all background sends (queued posts wait, nothing is lost).

After any incident that involved data loss, wrong external action, or exposure: write down the
timeline, cause, what was affected and the change that prevents a repeat, in `docs/incidents/`.
