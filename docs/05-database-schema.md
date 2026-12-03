# 05 - Database Schema

Date: 2026-10-20 | Status: Draft for review | Engine: PostgreSQL

## 1. Conventions

- PK: `id uuid` (v4). Timestamps `timestamptz` UTC. `created_at`, `updated_at` on every table.
- `owner_id uuid FK users(id)` on every user-data table; all unique constraints and indexes lead with `owner_id` where relevant.
- Money: `amount_minor bigint` + `currency char(3)`; never float or numeric for stored amounts.
- Encrypted columns marked (enc) are stored as bytea ciphertext with key id.
- Soft delete only where history matters (transactions, memory); hard delete on user request for privacy-driven purges.
- Enums as `varchar` with CHECK constraints (easier migrations than PG enums).

## 2. ER overview

```mermaid
erDiagram
    users ||--o{ devices : has
    users ||--o{ integrations : has
    integrations ||--o| oauth_credentials : holds
    users ||--o{ conversations : has
    conversations ||--o{ messages : contains
    conversations ||--o{ workflows : spawns
    workflows ||--o{ workflow_steps : has
    workflow_steps ||--o{ tool_invocations : runs
    workflows ||--o{ approvals : requires
    users ||--o{ events : receives
    events ||--o{ notifications : triggers
    notifications ||--o{ notification_deliveries : sent_as
    devices ||--o{ notification_deliveries : target
    users ||--o{ financial_accounts : owns
    financial_accounts ||--o{ transactions : holds
    merchants ||--o{ transactions : appears_in
    categories ||--o{ transactions : classifies
    users ||--o{ budgets : sets
    users ||--o{ savings_goals : sets
    devices ||--o{ phone_call_records : uploads
    devices ||--o{ phone_message_records : uploads
    users ||--o{ memory_items : stores
    users ||--o{ audit_log : generates
```

## 3. Tables

### Identity and devices

| Table | Columns | Keys / constraints | Indexes |
|---|---|---|---|
| users | id, email (unique), password_hash, timezone, default_currency, is_active, mfa_enabled | unique(email) | - |
| devices | id, owner_id, platform (android/ios/web/desktop), name, push_token (enc), push_provider, app_version, last_seen_at, revoked_at | | (owner_id, revoked_at) |
| refresh_tokens | id, owner_id, device_id, family_id, token_hash, expires_at, used_at, revoked_at | unique(token_hash) | (family_id), (device_id) |
| idempotency_keys | id, owner_id, key, endpoint, request_hash, response_status, response_body, expires_at | unique(owner_id, endpoint, key) | (expires_at) |

### Integrations

| Table | Columns | Keys / constraints | Indexes |
|---|---|---|---|
| integrations | id, owner_id, provider (google/microsoft/linkedin/...), kind (mail/calendar/social), status (connected/revoked/error), granted_scopes (jsonb), external_account_id, sync_cursor, last_synced_at, last_error | unique(owner_id, provider, kind, external_account_id) | (owner_id, status) |
| oauth_credentials | id, integration_id (unique FK), access_token (enc), refresh_token (enc), expires_at, key_id | unique(integration_id) | - |

### Conversations and agent

| Table | Columns | Keys / constraints | Indexes |
|---|---|---|---|
| conversations | id, owner_id, title, archived_at | | (owner_id, updated_at desc) |
| messages | id, owner_id, conversation_id, role (user/assistant/system_note), content, source (text/voice), status, token_usage (jsonb) | FK conversation | (conversation_id, created_at) |
| workflows | id, owner_id, conversation_id, goal, state, lease_expires_at, cancel_requested_at, cost_minor, error | CHECK state in table | (owner_id, state), (state, lease_expires_at) |
| workflow_steps | id, workflow_id, seq, tool_name, args (jsonb), state, started_at, finished_at | unique(workflow_id, seq) | |
| tool_invocations | id, owner_id, step_id, tool_name, idempotency_key, args_hash, status, result (jsonb), error, attempts | unique(owner_id, tool_name, idempotency_key) | (step_id) |
| approvals | id, owner_id, workflow_id, step_id, tool_name, action_payload (jsonb), payload_sha256, destination_summary, state (pending/approved/rejected/expired/consumed), expires_at, decided_at, decided_via_device_id, decision_factor | | (owner_id, state, expires_at) |

### Events and notifications

| Table | Columns | Keys / constraints | Indexes |
|---|---|---|---|
| events | id, owner_id, source (gmail/calendar/finance/phone/social/system), external_event_id, type, payload (jsonb, minimal), importance, processed_at, status | unique(owner_id, source, external_event_id) | (owner_id, status, created_at) |
| notifications | id, owner_id, event_id null, category, priority, title, body, group_key, state, suppressed_reason, scheduled_for | | (owner_id, created_at desc), (group_key) |
| notification_deliveries | id, notification_id, device_id, provider, status (queued/sent/failed_retry/failed_permanent/delivered_ack), attempts, last_error, sent_at | unique(notification_id, device_id) | (status) |
| notification_preferences | id, owner_id, category, integration_kind, enabled, min_priority, quiet_hours (jsonb) | unique(owner_id, category, integration_kind) | |

### Finance

| Table | Columns | Keys / constraints | Indexes |
|---|---|---|---|
| financial_accounts | id, owner_id, name, type (mpesa/bank/cash/card/other), currency, reported_balance_minor, reported_balance_at, include_in_spend | unique(owner_id, name) | |
| merchants | id, owner_id, name, normalized_name, default_category_id | unique(owner_id, normalized_name) | |
| categories | id, owner_id, name, parent_id, essential (bool) | unique(owner_id, name) | |
| import_batches | id, owner_id, account_id, source (csv/xlsx/sms/manual/api), file_ref, status, rows_total, rows_imported, rows_duplicate, rows_rejected, report (jsonb) | | (owner_id, created_at) |
| transactions | id, owner_id, account_id, batch_id, posted_at, amount_minor (signed), currency, kind, description, merchant_id, category_id, category_source (rule/manual/llm_suggested), provider_ref, fingerprint, verification (verified/unverified), counterparty_account_id null, deleted_at | unique(owner_id, account_id, fingerprint) | (owner_id, posted_at desc), (owner_id, merchant_id, posted_at), (owner_id, category_id, posted_at), (owner_id, kind, posted_at) |
| raw_sms_records | id, owner_id, device_id, sender, body (enc), received_at, parse_status (parsed/unparsed/rejected), transaction_id null | unique(device_id, source_record_id) | |
| budgets | id, owner_id, category_id, period (monthly), limit_minor, currency, active_from, active_to | unique(owner_id, category_id, active_from) | |
| savings_goals | id, owner_id, name, target_minor, currency, target_date, linked_account_id | | |
| recurring_expenses | id, owner_id, merchant_id, expected_minor, cadence, next_due, detected_by (manual/auto), confirmed | | (owner_id, next_due) |
| obligations | id, owner_id, name, amount_minor, due_day, essential | | |
| receipts | id, owner_id, transaction_id null, object_key, extracted (jsonb), extraction_status | | |
| accounting_policies | id, owner_id, treat_transfers_as_spend (bool default false), fee_treatment | unique(owner_id) | |
| financial_reports | id, owner_id, period_start, period_end, currency, definition_version, payload (jsonb), generated_at | | (owner_id, period_start) |
| recommendations | id, owner_id, kind, payload (jsonb: data, assumptions, impact, tradeoffs, confidence), state (new/accepted/rejected/expired), outcome (jsonb) | | (owner_id, state) |

Income records and expense records are not separate tables: they are transactions filtered by `kind`. This avoids duplicated data and double counting.

### Phone activity and mailbox/calendar metadata

| Table | Columns | Keys / constraints | Indexes |
|---|---|---|---|
| phone_call_records | id, owner_id, device_id, source_record_id, direction (incoming/outgoing/missed/rejected), started_at, duration_seconds, counterpart (enc), counterpart_hash, contact_name (enc, nullable) | unique(device_id, source_record_id) | (owner_id, started_at desc), (owner_id, direction, started_at) |
| phone_message_records | id, owner_id, device_id, source_record_id, direction, occurred_at, counterpart_hash, length_chars | unique(device_id, source_record_id) | (owner_id, occurred_at desc) |
| phone_collection_settings | id, owner_id, device_id, enabled, paused_at, retention_days | unique(owner_id, device_id) | |
| mail_messages | id, owner_id, integration_id, provider_message_id, thread_id, received_at, from_hash, subject (enc), labels (jsonb), is_unread, is_important, needs_reply, classification (jsonb) | unique(integration_id, provider_message_id) | (owner_id, received_at desc), (owner_id, is_unread) |
| calendar_events | id, owner_id, integration_id, provider_event_id, starts_at, ends_at, timezone, title (enc), status, recurrence_ref | unique(integration_id, provider_event_id) | (owner_id, starts_at) |

Email bodies are not stored by default; they are fetched on demand from Gmail and passed to the agent as untrusted data. Only metadata and classification results are cached.

### Memory, social, audit

| Table | Columns | Keys / constraints | Indexes |
|---|---|---|---|
| memory_items | id, owner_id, kind (preference/fact/workflow), key, value (jsonb), origin (user_stated/user_confirmed/model_proposed), confirmed_at, expires_at, deleted_at | unique(owner_id, kind, key) where deleted_at is null | |
| social_posts | id, owner_id, integration_id, state (draft/approved/scheduled/published/failed), content, scheduled_for, external_post_id, idempotency_key | unique(owner_id, idempotency_key) | |
| audit_log | id, owner_id, actor (user/agent/system), action, target_type, target_id, device_id, ip, detail (jsonb), occurred_at | append-only | (owner_id, occurred_at desc), (action) |

## 4. Data ownership

- Every row belongs to one `owner_id`. Selectors and a DRF permission class enforce it. Tests create two owners and assert cross-access returns 404.
- Provider data remains authoritative at the provider; local copies are caches or minimal metadata with a documented reason.

## 5. Retention (defaults, configurable)

| Data | Default |
|---|---|
| phone_call_records / phone_message_records detail | 90 days; daily aggregates kept |
| raw_sms_records | 12 months |
| events | 90 days |
| notification_deliveries | 90 days |
| tool_invocations, workflows | 12 months |
| audit_log | 24 months |
| memory_items | until deleted or expires_at |
| transactions | until user deletes |

Purge jobs run via Celery beat and write audit entries.

## 6. Migration strategy

Django migrations only; one migration per logical change; no data and schema change in the same migration; reversible where feasible; CI runs `makemigrations --check` and applies migrations to an empty DB and to a seeded snapshot. Audit-log append-only rule applied by a DB role without UPDATE/DELETE grants (Phase 2).

## 7. Phase 2 implementation notes (deviations from the design above)

| Table | Design | As built in Phase 2 | Reason |
|---|---|---|---|
| users | includes `mfa_enabled` | no flag; two tables `mfa_credentials` and `mfa_recovery_codes` (migration `accounts.0002_mfa`) | A flag can drift from the credential. "Enabled" is derived: a credential with `confirmed_at` set (ADR-019) |
| devices | includes `push_token (enc)`, `push_provider` | fields not created | Added in Phase 8 with the notification pipeline and the field-encryption module |
| refresh_tokens | `(id, owner_id, device_id, family_id, token_hash, ...)` | as designed, `owner_id` is a foreign key via `OwnedModel` | Consistent owner scoping |
| audit_log | `owner_id` | plain nullable UUID (not a foreign key) | History must survive user deletion; failed logins for unknown users have no owner |
| audit_log | retention 24 months | NOT yet purgeable | A trigger rejects every UPDATE and DELETE. The purge path (privileged purge function or a separate database role) is a Phase 14 task |
| audit_log | append-only via restricted DB role | row trigger plus Python guards | The role-based layer (including TRUNCATE) is added at deployment hardening |

## 8. Phase 3 implementation notes (deviations from the design above)

| Table | Design | As built in Phase 3 | Reason |
|---|---|---|---|
| transactions | `posted_at` only | adds `posted_on` (local calendar date) and `has_time` | Month and day boundaries must follow the owner's calendar, and statement rows often have a date but no time. `posted_on` is stored, not derived, so reports never depend on server timezone |
| transactions | unique(owner_id, account_id, fingerprint) | partial unique index `tx_unique_live_fingerprint` on the same columns WHERE `deleted_at IS NULL` | A soft-deleted row must not block re-importing the same statement |
| transactions | `amount_minor` signed | adds a CHECK `tx_sign_matches_kind`: inflow kinds positive, outflow kinds negative | A flipped sign would corrupt every total; the database refuses it |
| transactions | `counterparty_account_id` | not created | Transfer matching is a later phase; transfers are currently flagged by kind only |
| import_batches | `file_ref`, source csv/xlsx/sms/manual/api | `file_sha256` instead of a stored file; only csv used | The file is never stored (privacy); the hash proves which file was imported |
| import_batches | status | completed, completed_with_rejections, failed; policy partial or atomic | Maps SRS-FIN-03 |
| category_rules | not in the design | new table, unique(owner, match_type, pattern) | Deterministic categorization without regular expressions (ReDoS) |
| idempotency_keys | not in the design | new table in `common`, unique(owner, endpoint, key), 24 h TTL | Implements the `Idempotency-Key` rule for POSTs (threat T11) |
| budgets, savings_goals, recurring_expenses, obligations, receipts, financial_reports, recommendations, raw_sms_records | listed | not created | Belong to later phases (4, 9) |

Fingerprint rules (version `v1`): with a provider reference the fingerprint is owner, account and reference only, so the same transaction matches even if its description or date was edited by the bank. Without a reference it is owner, account, local date, amount, currency and normalized description. Manual entries without a reference get a random fingerprint so a user can record two identical purchases.

Known limitation: two genuinely identical statement rows with no reference cannot be told apart from a re-sent row, so within one import they count as one (reported as a duplicate). Statements that carry a reference column are not affected.

## 9. Phase 4 implementation notes (deviations from the design above)

| Table | Design | As built in Phase 4 | Reason |
|---|---|---|---|
| phone_call_records | `counterpart (enc)`, `contact_name (enc)` | only `counterpart_hash` (HMAC-SHA256 under `PHONE_HASH_KEY`, salted per owner); no contact name | The field-encryption module arrives in Phase 6. Until then nothing reversible is stored, which is safer than storing plaintext. "Calls from a given person" statistics still work through the hash |
| phone_message_records | `direction`, `counterpart_hash`, `length_chars` | as designed | |
| phone_collection_settings | `unique(owner, device)` | one row per device (`OneToOne` to device), adds `last_upload_at` | The dashboard's `data_as_of` for phone cards |
| phone_collection_settings | enabled default | default is off (opt-in) | FR-PHN-003 |
| raw_sms_records | sender, body (enc), parse_status incl. `rejected` | table is `phone_financial_sms_records`: sender, SHA-256 of the body, parse status, template, reason, link to the transaction; **no body** | No encryption yet, and the body holds balances and names. Messages from non-allowlisted senders are not stored at all (counted in the response only), so `rejected` is stored only for allowlisted senders whose values were impossible |
| financial_accounts | | an account named "M-PESA" of type `mpesa` is created on the first parsed SMS (reused if present) | Needed to hold SMS-derived transactions; audited |
| idempotency_keys | | now also used by the three phone batch endpoints | Collector retries on flaky networks |

Retention: `retention_days` per device (default 90, maximum 365) is applied daily by the `phonelog.purge_expired` Celery task (scheduled in `CELERY_BEAT_SCHEDULE`, together with the idempotency-key purge that was unscheduled in Phase 3).


## 10. Phase 5 implementation notes (deviations from the design above)
- Tables added: `conversations`, `messages`, `workflows`, `workflow_steps`, `approvals`, `tool_invocations`, `agent_settings`.
- `tool_invocations` (unique on owner, tool, idempotency key) is the execution ledger: the effect of a change and its invocation row commit in one transaction, which is what makes a replay safe. Not in the original design.
- `agent_settings` holds the permissions the owner has granted (reads on by default, `finance.write` off). Not in the original design.
- Approval states gain `cancelled` (the workflow was cancelled while the approval was open).
- Workflows keep token counters (`tokens_in`, `tokens_out`) instead of a `cost_minor` figure: provider prices change and are not known to the server. Cost reporting is deferred.
- At most one active workflow per conversation (partial unique index `wf_one_active_per_conversation`).
- Workflow steps store arguments and the text returned to the model; results containing outsider text are stored already wrapped.

## 11. Phase 6 implementation notes
- Tables added: `integrations_integration`, `integrations_oauthcredential`, `integrations_oauthstate`, `mailbox_mailmessage`.
- `Integration` is unique per owner, provider and kind. Statuses: connected, degraded (provider unavailable, retrying), reauth_required (grant lost), revoked, error. `reauth_required` and `degraded` are additions to the design.
- `OAuthCredential` holds access and refresh tokens sealed with AES-256-GCM; the context string binds each value to its row. Disconnect deletes the row.
- `OAuthState` keeps only the SHA-256 of the state; the PKCE verifier is sealed; single use, 10 minute lifetime.
- `MailMessage` stores metadata only: sealed subject, keyed hash of the sender, labels, flags and the rule list that produced them. No snippet, no body.
- Not built: phone-activity fields are still hashed rather than sealed; the sealing helper now exists for that follow-up.

## 12. Phase 7 implementation notes
- Table added: `scheduling_calendarevent`; `Integration.kind` gains `calendar` (unique per owner, provider and kind, so one mail and one calendar connection per owner and provider).
- One row per occurrence inside the sync window (repeating events are expanded by the provider, so no recurrence rules are interpreted here). Unique per integration and provider event id; an index on (owner, starts_at).
- Title and location are sealed (AES-256-GCM, context bound to the row). Descriptions and attendee addresses are never stored; only a guest count is.
- Additions to the design: `all_day`, `blocks_time` (false for all-day, free-marked and declined events), `self_response`, `is_organizer`, `attendee_count`, `has_conference`, `etag` (the version an update or cancel must present), `provider_updated_at`.
- All-day events are stored as local midnights in the owner's zone, so ordering and overlap work uniformly.

## 13. Phase 8 implementation notes
- Tables added: `events_event`, `notifications_notification`, `notifications_notificationdelivery`, `notifications_notificationpreference`, `notifications_notificationsettings`. `devices_device` gains `push_provider`, `push_token_sealed` (AES-256-GCM, context bound), `push_token_hash` (lookup and dedup) and `push_registered_at`.
- `events_event`: unique (owner, source, external_event_id), so a repeated webhook or sync collapses into one row and increments `duplicate_count`. Status `new` or `processed`; processing is idempotent and re-runnable.
- `notifications_notification`: states `held`, `ready`, `dispatched`, `suppressed`. Held notifications (quiet hours, grouping cooldown) merge by `group_key` and raise `group_count`. Title and body are generic text from fixed templates; no message subjects, event titles or amounts are stored here.
- `notifications_notificationdelivery`: one row per notification and device; states `queued`, `sent`, `failed_retry`, `failed_permanent`, `delivered_ack`; `next_attempt_at`, `attempts` and a lease for crash recovery.
- Deviation from the design: quiet hours are one window per owner (`NotificationSettings`), not per category. Per-category preferences cover the minimum priority.
- Retention: events older than 90 days are purged daily.

## 14. Phase 9 implementation notes
- `budgets` (finance): owner, nullable `category` (null = overall), `limit_minor` > 0 (CHECK), `currency`. Unique per owner and category, and one overall budget per owner (partial unique indexes). A category budget includes its sub-categories.
- `recommendations` (advisor): `kind`, `dedupe_key`, `title`, `summary`, `estimated_monthly_minor`, `currency`, `payload` (JSON), `rules_version`, `state` (new, accepted, rejected, expired), `decided_at`, `reject_reason`, `review_on`, `outcome` (JSON, set once).
- Database guarantees: a CHECK requires the payload to hold `data`, `assumptions`, `impact`, `tradeoffs`, `uncertainty` and `tracking`; a partial unique index allows one open (new or accepted) recommendation per owner and subject.
- Payload shape: `impact` has monthly, annual, low and high estimates, the basis, and `is_estimate: true`; `tracking` has the metric, subject, baseline, target, window (30 days) and method.
- Nothing is stored for recurring charges, anomalies, budget status or scenarios: they are computed on request from transactions with the same inclusion rules as the monthly report.

## 15. Phase 13 implementation notes (social)
Tables: `social_accounts` (one per owner; sealed Page token, status), `social_connect_states` (single-use authorization state and, when a login offers several Pages, the sealed candidate list for 15 minutes), `social_posts` (text, link, Page copied from the account, `content_sha256`, state, approval fields, lease and attempt fields, external id, error code), `social_post_metrics` (append-only snapshots: reactions, comments, shares, fetched_at). Constraints: one account per owner; valid state values; a unique partial index on (owner, request_key) so one assistant step makes one post; and `social_post_live_means_approved`, which refuses a queued, publishing or published row whose `approved_sha256` differs from `content_sha256`.
