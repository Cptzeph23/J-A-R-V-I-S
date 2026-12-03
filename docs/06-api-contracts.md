# 06 - API Contracts

Date: 2026-10-20 | Status: Draft for review

The machine-readable OpenAPI 3.1 file will live at `docs/api/openapi.yaml` and is generated and checked in CI starting Phase 1. This document fixes the surface and rules.

## 1. Global rules

| Topic | Rule |
|---|---|
| Base path | `/api/v1` |
| Auth | `Authorization: Bearer <access token>` except login, refresh, health, OAuth callback, provider webhooks |
| Content type | `application/json`; SSE for streams |
| Ownership | Every resource scoped to the authenticated owner; foreign IDs return 404 |
| Idempotency | `Idempotency-Key` header required on POST that creates or mutates (marked IDEM) |
| Pagination | Cursor: `?limit=<=100&cursor=<opaque>`; response `{results, next_cursor}` |
| Time | ISO 8601 UTC in payloads; dashboard accepts `tz` default from user profile |
| Money | `{ "amount_minor": 12500, "currency": "KES" }` |
| Rate limits | Auth and agent endpoints limited; 429 with `Retry-After` |
| Tracing | `X-Request-ID` returned on every response |

### Error envelope

```json
{ "error": { "code": "validation_error", "message": "Human readable", "details": {}, "request_id": "..." } }
```

| HTTP | code | Meaning |
|---|---|---|
| 400 | validation_error | Schema or business validation failed |
| 401 | unauthenticated | Missing/invalid/expired token |
| 403 | forbidden | Authenticated but not permitted (or policy denied) |
| 404 | not_found | Missing or not owned |
| 409 | conflict | State conflict or duplicate (finance also uses `duplicate_transaction`) |
| 409 | idempotency_conflict | Same `Idempotency-Key` reused with a different request |
| 409 | collection_disabled, collection_paused | Phone upload while collection is off or paused |
| 403 | collection_unsupported | Phone upload from a device that is not Android |
| 413 | payload_too_large | Request body above the hard limit (3 MiB) |
| 422 | approval_required | Action needs approval; body includes approval id |
| 429 | rate_limited | Too many requests |
| 502 | provider_error | External provider failure |
| 503 | degraded | Dependency unavailable |

## 2. Endpoints

### Auth and devices

| Method | Path | Notes |
|---|---|---|
| POST | /auth/login | Body: email, password, device {platform, name}. 200 returns access, refresh. When two-factor is on: **202** `{mfa_required: true, mfa_token, mfa_expires_at}` and no session (the device is created only after step two) |
| POST | /auth/mfa/verify | Anonymous, throttled. Body: mfa_token, code (6-digit authenticator code or a recovery code). 200 returns the same body as login. 401 for a wrong, reused or expired code; 429 with `Retry-After` after 5 consecutive failures (15 minutes) |
| GET | /auth/mfa | `{enabled, enrollment_pending, recovery_codes_remaining}` |
| POST | /auth/mfa/enroll | Returns `{secret, otpauth_uri}` once. Not active until confirmed. 409 when already on |
| POST | /auth/mfa/confirm | Body: code. Turns it on; returns `{recovery_codes}` (10, shown once) |
| POST | /auth/mfa/recovery-codes | Body: code (current authenticator code). Replaces all recovery codes |
| POST | /auth/mfa/disable | Body: password, code (authenticator or recovery). 204. Removes the factor and codes |
| POST | /auth/refresh | Rotating refresh; reuse revokes family |
| POST | /auth/logout | Revokes current device session |
| GET | /devices | List devices |
| PATCH | /devices/{id} | Update name, push token |
| DELETE | /devices/{id} | Revoke device and tokens |
| POST | /devices/{id}/push-token | Register FCM/APNs token |

### Conversations and agent

| Method | Path | Notes |
|---|---|---|
| GET/POST | /conversations | POST IDEM |
| GET | /conversations/{id}/messages | Paginated |
| POST | /conversations/{id}/messages | IDEM; starts agent run; returns message + workflow id |
| GET | /conversations/{id}/stream | SSE: tokens, step updates, approval prompts |
| GET | /workflows | Filter by state |
| GET | /workflows/{id} | Steps, invocations, status |
| POST | /workflows/{id}/cancel | Idempotent |
| GET | /approvals | Pending and history |
| GET | /approvals/{id} | Exact action, destination, data |
| POST | /approvals/{id}/decide | Body: decision, payload_sha256 echo, confirmation factor; voice-origin requests rejected for sensitive tools |

There is no public endpoint that invokes a tool directly.

### Integrations

| Method | Path | Notes |
|---|---|---|
| GET | /integrations | Status per integration |
| POST | /integrations/{provider}/connect | Returns authorization URL |
| GET | /integrations/{provider}/callback | State + PKCE validated |
| POST | /integrations/{id}/disconnect | Revokes at provider, deletes tokens |
| POST | /integrations/{id}/sync | Trigger incremental sync (rate limited) |
| POST | /webhooks/{provider} | Provider-authenticated; no bearer |

### Mail and calendar (client-facing reads; mutations go through agent/approval)

| Method | Path | Notes |
|---|---|---|
| GET | /mail/messages | Filters: unread, important, needs_reply, date range |
| GET | /mail/messages/{id} | Metadata + on-demand fetch flag |
| GET | /mail/summary | Daily/weekly summary |
| GET | /calendar/events | Range query |
| GET | /calendar/summary | Day/week |

### Finance

| Method | Path | Notes |
|---|---|---|
| GET/POST | /finance/accounts | POST IDEM |
| GET/POST | /finance/transactions | POST IDEM; filters: date, account, category, merchant, kind |
| PATCH/DELETE | /finance/transactions/{id} | Category edit, soft delete |
| POST | /finance/imports | Multipart CSV/XLSX; IDEM; returns batch id |
| GET | /finance/imports/{id} | Counts imported/duplicate/rejected with reasons |
| GET/POST | /finance/categories, /finance/merchants | |
| GET/POST/PATCH | /finance/budgets | |
| GET/POST/PATCH | /finance/savings-goals | |
| GET | /finance/reports/monthly?month=YYYY-MM | Full report object per SRS-FIN-05 |
| GET | /finance/recurring | Detected and confirmed |
| GET | /finance/recommendations | |
| POST | /finance/recommendations/{id}/decide | accept/reject |

#### As built in Phase 3 (authoritative: `docs/api/openapi.yaml`)

| Method | Path | Notes |
|---|---|---|
| GET, POST | /finance/accounts | Currency fixed at creation; unique name per owner (409) |
| GET, PATCH | /finance/accounts/{id} | Name, type, include_in_spend, reported balance (must match currency, needs its date) |
| GET, POST | /finance/categories | Optional `parent`; unique name per owner |
| PATCH | /finance/categories/{id} | Re-parenting that would create a cycle is rejected (400) |
| GET, POST | /finance/category-rules | `match_type` exact, starts_with or contains; no regular expressions; unique per (match_type, pattern) |
| DELETE | /finance/category-rules/{id} | Stored categories are not rewritten |
| GET | /finance/merchants | Created automatically from entries and imports |
| GET, POST | /finance/transactions | POST requires `Idempotency-Key`. Exactly one of `posted_at` (must carry a UTC offset) or `posted_on` (date). Filters: account, category, merchant, kind, date_from, date_to, uncategorized. Ordered newest first |
| GET, PATCH, DELETE | /finance/transactions/{id} | PATCH changes description, merchant, category, verification only; amount, date, kind and account are immutable (delete and re-enter). DELETE is a soft delete |
| GET, POST | /finance/imports | POST is multipart and requires `Idempotency-Key`. Fields: account, file (CSV, max 2 MiB, 5000 rows), date_format (whitelist), amount_mode (signed or debit_credit), policy (partial or atomic), optional column_map (JSON) |
| GET | /finance/imports/{id} | Counts and per-row rejection reasons (row numbers and reason codes only, never row contents) |
| GET, PUT | /finance/accounting-policy | `treat_transfers_as_spend`, default false |
| GET | /finance/reports/monthly?month=YYYY-MM&currency= | Report object per SRS-FIN-05, definition version `cashflow-v1` |

Notes: paths have no trailing slash. An `atomic` import with a rejected row returns 201 with `status: "failed"` and stores nothing (the batch is the record of the failure). XLSX import, budgets, savings goals, recurring detection and recommendations are not built yet (later phases). Body ids that are not the caller's return 400 `{field: ["Unknown id."]}`, identical to a non-existent id; path ids that are not the caller's return 404.

### Phone activity (Android collector)

| Method | Path | Notes |
|---|---|---|
| POST | /phone/calls/batch | IDEM; up to N records; dedup by source_record_id |
| POST | /phone/messages/batch | IDEM; metadata only |
| POST | /phone/sms/financial/batch | IDEM; allowlisted senders; returns parse results |
| GET/PUT | /phone/collection-settings | Enabled, pause, retention |
| DELETE | /phone/records | Purge on request |

#### As built in Phase 4 (authoritative: `docs/api/openapi.yaml`)

| Method | Path | Notes |
|---|---|---|
| POST | /phone/calls/batch | Android only. `Idempotency-Key` required. Body `{records: [...]}`, at most 500 (`PHONE_MAX_BATCH`). Per record: source_record_id, direction (incoming, outgoing, missed, rejected), started_at (with UTC offset), duration_seconds, optional counterpart (hashed, never stored). Response `{received, created, duplicates, rejected: [{index, errors}]}`; a bad record never blocks the others |
| POST | /phone/messages/batch | Same envelope. Per record: source_record_id, direction (incoming, outgoing), occurred_at, length_chars, optional counterpart. No text |
| POST | /phone/sms/financial/batch | Same envelope. Per record: source_record_id, sender, received_at, body. Only allowlisted senders are parsed; the body is discarded after parsing. Response adds `parsed, unparsed, rejected, transactions_created, results[]` |
| GET, PUT | /phone/collection-settings | For the calling device. `enabled` (default false), `paused`, `retention_days` (1 to 365). While off or paused uploads return 409 |
| DELETE | /phone/records | Query: exactly one of `before=<datetime>` or `all=true`, optional `kinds=calls,messages,sms`. Returns `{deleted: {...}}`. Transactions already created from SMS are finance data and stay |

#### As built in Phase 4: dashboard

All endpoints are GET, owner-scoped, readable from any device platform, and never write. Parameters (cards with a range): `range` = today (default), week (Monday to Sunday), month, or custom with `from` and `to` (inclusive, at most 366 days); `tz` (IANA name, defaults to the profile timezone); `currency` (defaults to the profile currency).

| Path | Returns |
|---|---|
| /dashboard/summary | `range` plus every card below |
| /dashboard/spending | total, included_count, by_merchant, by_category (gaps as `uncategorized`), by_account, by_day (every day of the range), by_hour (owner timezone) plus `untimed`, top_transactions, excluded (count, by_reason), unverified_included, definition_version `cashflow-v1`. Every breakdown sums to `total` |
| /dashboard/calls | received, missed, outgoing, rejected, total_duration_seconds, by_day, collecting |
| /dashboard/messages | sent, received, by_day, collecting |
| /dashboard/email | not available until Phase 6 |
| /dashboard/activity | pending_approvals, unread_notifications (total and by priority), active_workflows. Always available (Phase 10) |

Every card carries `available`, `reason`, `source` and `data_as_of` (UTC, `Z` suffix). A card that is not available has no numbers: it never reports zero for something that was not measured. Reasons: `no_transactions_recorded`, `collection_not_enabled`, `no_data_received_yet`, `mail_not_connected`, `not_available_yet`. Responses are cached for at most 60 seconds per owner and parameter set and are invalidated by any write that feeds them.

### Dashboard (read-only)

| Method | Path | Returns |
|---|---|---|
| GET | /dashboard/summary?range=today|week|month|custom&from&to&tz | All cards below with `data_as_of`, `source` |
| GET | /dashboard/spending | total, by_merchant[], by_category[], by_hour[], by_account[], top_transactions[] |
| GET | /dashboard/calls | received, missed, outgoing, rejected, total_duration_seconds, by_day[] |
| GET | /dashboard/messages | sent, received, by_day[] |
| GET | /dashboard/email | received, unread, unanswered, important, by_day[] |
| GET | /dashboard/activity | tasks by state, pending approvals, notifications by priority |

Example `/dashboard/spending` response:

```json
{
  "range": {"from": "2026-10-20T00:00:00+03:00", "to": "2026-10-20T23:59:59+03:00"},
  "currency": "KES",
  "total": {"amount_minor": 345000, "currency": "KES"},
  "by_merchant": [{"merchant": "Naivas", "total": {"amount_minor": 210000, "currency": "KES"}, "count": 2}],
  "by_category": [{"category": "Groceries", "total": {"amount_minor": 210000, "currency": "KES"}}],
  "excluded": {"transfers": 1, "unverified": 0},
  "data_as_of": "2026-10-20T12:10:03Z",
  "source": "transactions"
}
```

### Notifications and preferences

| Method | Path | Notes |
|---|---|---|
| GET | /notifications | Paginated |
| POST | /notifications/{id}/ack | Mark read |
| GET/PUT | /notification-preferences | Per category/integration, quiet hours |

### Memory and preferences

| Method | Path | Notes |
|---|---|---|
| GET | /memory | Inspect all stored items, with origin |
| POST | /memory | Add explicit item; IDEM |
| PATCH/DELETE | /memory/{id} | Correct or delete |
| GET | /preferences | Autonomy, approval, voice, retention settings |
| PUT | /preferences | Update |
| POST | /account/export | Starts export job |
| DELETE | /account/data | Deletion request (confirmation required) |

### System

| Method | Path | Notes |
|---|---|---|
| GET | /health/live | No auth; process up |
| GET | /health/ready | No auth; DB, Redis reachable |

## 3. Authorization matrix summary

| Resource | Rule |
|---|---|
| All owner data | owner_id == request.user.id |
| /webhooks/* | Provider signature or token verification, no bearer |
| /approvals/{id}/decide | Authenticated device session, non-voice channel for sensitive tools, hash must match |
| /phone/* | Device session with platform=android |
| Provider credentials | Never returned by any endpoint |

## 4. Contract testing

OpenAPI generated from DRF serializers (drf-spectacular, version verified in Phase 1), schema diff checked in CI, schemathesis-style contract tests against test settings.

## 5. As built in Phase 5 (`/api/v1/agent/`)
All routes require authentication and are owner-scoped (another owner's id returns 404).

| Method and path | Notes |
|---|---|
| `GET, POST /conversations` | POST needs `Idempotency-Key`; body `{title?}` |
| `GET /conversations/{id}` | |
| `GET, POST /conversations/{id}/messages` | POST needs `Idempotency-Key`, rate limited (scope `agent`, 30/min); body `{content, source: text or voice}`; returns 202 `{message, workflow}`. 409 `workflow_active` while a run is open, 409 for an archived conversation, 429 `daily_budget_exceeded` |
| `GET /workflows?state=&conversation=` | |
| `GET /workflows/{id}` | includes `steps` (tool, arguments, state, error code) |
| `POST /workflows/{id}/cancel` | idempotent; idle runs stop now, working runs stop after the current step |
| `GET /approvals?state=` and `GET /approvals/{id}` | shows the exact action, `payload_sha256` and `destination_summary` |
| `POST /approvals/{id}/decision` | body `{decision: approve or reject, payload_sha256, confirmation: tap or voice}`. Approving needs the echoed hash and a tap. 409 `approval_expired`, `approval_not_pending`. Repeating the same decision is safe |
| `GET, PUT /agent/settings` | `granted_permissions`; PUT is audited |

Workflow progress stream (Phase 10): `GET /workflows/{id}/stream` is server-sent events with `snapshot` (workflow detail, pending approvals, answer), `done`, `timeout` (after 55 s, reconnect) and `gone`; `retry: 3000`; `: ping` every 15 s; rate scope `stream` 60/min; owner scoped (404 otherwise). Snapshots are sent when state changes. There is no token streaming.

Not built (deferred): conversation rename or archive endpoints.

## 6. As built in Phase 6
| Method and path | Notes |
|---|---|
| `GET /integrations` | owner's connections: provider, kind, status, account, last sync, last error code |
| `POST /integrations/connect` | body `{provider: google, kind: mail}`; returns `{authorization_url}`; 503 `provider_not_configured` when the server has no Google client |
| `GET /integrations/oauth/callback` | no bearer token; the single-use `state` identifies the owner; JSON, or a redirect to `OAUTH_POST_CONNECT_URL`; 400 `invalid_oauth_state`, `oauth_denied`, `scope_not_granted`; rate limited 30/min per client address |
| `GET, DELETE /integrations/{id}` | DELETE disconnects: revoke at provider (best effort), always delete tokens and cached mail, audit; repeatable |
| `POST /integrations/{id}/sync` | 202; 429 `sync_too_soon` (one a minute); 409 if disconnected |
| `GET /mail/messages?unread=&needs_reply=&important=&category=` | synced metadata, newest first; subject decrypted for the owner |

Agent additions: tools `mail_list_recent` and `mail_read_message` (permission `mail.read`, not granted by default; results untrusted). The dashboard `email` card is live (`unread`, `important_unread`, `needs_reply`, `degraded`).

## 7. As built in Phase 7
| Method and path | Notes |
|---|---|
| `GET /calendar/events?from=&to=` | local dates (inclusive), at most 92 days; returns `{available, reason, timezone, data_as_of, events[]}`; reasons `calendar_not_connected`, `reconnect_needed`, `first_sync_pending`; titles decrypted for the owner; each event carries a `version` |
| `GET /calendar/summary?scope=day\|week&date=` | busy minutes, `conflicts`, `free_windows`, `next_event`, per-day counts and the assumptions used; week is Monday to Sunday in the owner's zone |
| `POST /integrations/connect` | now also accepts `kind: calendar` |

There are no calendar write endpoints. Changes are made only by agent tools, each of which waits for an approval that names the exact action.

Agent tools: reads `calendar_list_events`, `calendar_summary`, `calendar_find_conflicts` (permission `calendar.read`, results untrusted); writes `calendar_create_event`, `calendar_update_event`, `calendar_cancel_event` (permission `calendar.write`, approval each). Neither permission is granted by default. Errors reported to the model: `calendar_unavailable`, `not_found`, `not_allowed`, `event_changed`, `event_deleted`, `invalid_time`.

## 8. As built in Phase 8
| Method and path | Notes |
|---|---|
| `GET /notifications` | cursor page, newest first; optional `state` filter; each item has `priority`, `category`, `group_count`, `read_at` and delivery status per device |
| `POST /notifications/{id}/ack` | marks read and the device delivery as `delivered_ack`; idempotent; foreign ids return 404 |
| `GET`/`PUT /notification-preferences` | per-category `enabled` and `min_priority`; quiet hours `quiet_start`, `quiet_end`, `critical_overrides_quiet` |
| `POST /devices/{id}/push-token` | registers an FCM token (sealed at rest); `DELETE` clears it |
| `POST /webhooks/google-pubsub?token=` | Gmail push trigger. Shared-secret token compared in constant time; wrong token returns 401 `invalid_webhook_token`; body limited to 16 KiB; throttled 120 per minute; always answers 204 for a valid token so the provider does not retry-storm. Duplicate deliveries are counted and dropped |

## 9. As built in Phase 9
| Method and path | Notes |
|---|---|
| `GET`/`POST /finance/budgets` | list and create; 409 `conflict` for a second budget on the same category or a second overall budget |
| `PATCH`/`DELETE /finance/budgets/{id}` | change the limit or remove |
| `GET /finance/budgets/status?month=` | spent, remaining, share used, state, and a labelled projection (current month, from day 7) |
| `GET /advisor/recurring` | repeating charges with cadence, monthly equivalent, confidence and the evidence |
| `GET /advisor/anomalies?month=` | categories and purchases far above the owner's history, plus categories skipped for short history |
| `GET /advisor/recommendations?state=` | cursor page |
| `POST /advisor/recommendations/refresh` | recompute; idempotent |
| `POST /advisor/recommendations/{id}/accept` | starts the 30 day window; repeating is safe; 409 once rejected or expired |
| `POST /advisor/recommendations/{id}/reject` | body `reason`; hides the subject for 90 days |
| `POST /advisor/scenarios` | body `horizon_months`, `adjustments` (reduce_category, cancel_recurring, change_income, add_expense); stores nothing |

Accepting a recommendation changes nothing in the owner's accounts; it records the decision for measurement.

## 10. As built in Phase 13 (`/api/v1/social/`)
| Endpoint | Purpose |
|---|---|
| GET, DELETE /account | connected Page (404 if never connected); disconnect (deletes the token, cancels approved or queued posts) |
| POST /connect | consent URL (single use, 10 minutes) |
| GET /oauth/callback | provider redirect; unauthenticated, bound to the single-use state; redirects to `SOCIAL_POST_CONNECT_URL?status=connected|select_page|error` |
| GET /connect/candidates, POST /connect/select | choose a Page when the login offers several |
| GET, POST /posts | list (cursor, `state` filter); create draft (Idempotency-Key required) |
| GET, PATCH /posts/{id} | read; edit (returns an approved or failed post to draft) |
| POST /posts/{id}/approve | `{content_sha256, confirmation: "tap"}`; 409 `content_changed` on a hash mismatch |
| POST /posts/{id}/publish | queue an approved post; 202; repeating is safe; 409 `outcome_uncertain` when the outcome is unknown |
| POST /posts/{id}/cancel, /reconcile, /resolve | cancel; look for the post on the Page; owner states `published` or `not_published` |
| GET /analytics, POST /analytics/refresh | engagement summary with `data_as_of`; refresh posts not refreshed in 6 hours |
Errors: `social_not_connected`, `content_changed`, `approval_expired`, `post_not_approved`, `post_state_conflict`, `daily_post_limit`, `outcome_uncertain`, `invalid_post`, `provider_not_configured`, `invalid_oauth_state`, `oauth_denied`, `no_page_access`. Agent tools: `social_list_posts`, `social_analytics` (need `social.read`), `social_publish_post` (needs `social.write`, always asks for approval).
