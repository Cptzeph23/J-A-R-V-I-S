# PROJECT STATUS

Last updated: 2026-11-30

## Phase 1 - Backend foundation: APPROVED (2026-10-22)
## Phase 2 - Authentication, devices, audit log: APPROVED (2026-10-26)

## Phase 3 - Finance core: APPROVED (2026-10-30, by your "proceed")

## Phase 4 - Phone activity ingest and dashboard API: APPROVED (2026-11-02, by your "proceed")

Verified 2026-10-30 (Python 3.13, Django 6.1.2, PostgreSQL 16, local Redis), `make check` exit 0:

| Check | Result |
|---|---|
| `ruff check` / `ruff format --check` | clean |
| `mypy` strict | no issues (478 files) |
| `makemigrations --check` | no changes |
| `pytest --cov` | 821 passed (585 before this phase), 97% coverage |
| OpenAPI generate (`--fail-on-warn`) and drift test | pass |
| `bandit` / `pip-audit` | exit 0 / no known vulnerabilities |
| `manage.py check --deploy` (prod settings) | no issues |

### Delivered (details in docs/06 "As built in Phase 4", docs/09, docs/05 section 9)
- Android-only upload endpoints for calls, message metadata and financial SMS (batches of up to 500, `Idempotency-Key`, dedup by device and source record id).
- Collection is opt-in per device, can be paused (uploads refused with 409), purged on request, and expires by retention (daily task).
- Phone numbers are stored only as keyed hashes; SMS text is never stored (only a hash, parse status and template).
- M-PESA SMS parser built from your eight screenshots (send, paid, paybill with account, Fuliza notice). Anything else from an allowlisted sender is counted as `unparsed`, never guessed.
- SMS-created transactions are `unverified` until a statement import contains the same M-PESA code.
- Dashboard API: spending (by merchant, category, account, day, hour; gaps shown as `uncategorized`), calls, messages, summary; email and activity cards report "not available" until Phases 6 and 5/8 rather than zero. Every card carries `available`, `source`, `data_as_of`. Day boundaries use your timezone, including 23 and 25 hour days. Short cache, invalidated on every write.
- Acceptance: SRS-PHN-01/02, SRS-DSH-01/02/03 PASSING; dashboard totals match independent ground truth on 12 months of data; query counts are constant as data grows.

### Found while verifying this phase
The Phase 4 code and docs were already on disk when this session resumed (written 2026-10-29), but `make check` failed on two type errors in the dashboard cache test and a view import. Fixed; I then re-verified everything above myself. Two real M-PESA receipt codes had also been copied into a test and a doc; replaced with made-up codes (names were already fictional).

## Phase 5 - Agent core: APPROVED (2026-11-13, by your "proceed")

Verified 2026-11-13 (Python 3.13, Django 6.1.2, PostgreSQL 16, local Redis), `make check` exit 0:

| Check | Result |
|---|---|
| `ruff check` / `ruff format --check` | clean |
| `mypy` strict | no issues (482 files) |
| `pytest --cov` | 1102 passed (821 before this phase), 97% coverage |
| OpenAPI generate and drift test | pass |
| `bandit` / `pip-audit` | pass / no known vulnerabilities |
| `manage.py check --deploy` | no issues |

### Delivered (details in docs/05 section 10, docs/06 section 5, docs/07 Phase 5 notes)
- Conversations, messages, workflows, steps, approvals, tool execution ledger and per-owner tool permissions.
- A fixed workflow state machine; illegal transitions are refused and audited. One run per conversation; a lease keeps two workers off one workflow.
- Tool registry with schema-validated inputs. Seven tools: read-only finance and dashboard tools, and one change (`finance_set_transaction_category`). No tool can move money or send anything outward; the registry refuses to build if one is added.
- Policy engine independent of model text. Every change needs an approval bound to the exact action (SHA-256 over owner, workflow, step, tool, arguments), decided by the owner with a tap, single use, expiring after 15 minutes. Permissions are re-checked after approval.
- Text from outsiders (merchant names, descriptions) reaches the model only escaped and wrapped, and marks the run tainted; the approval shows that.
- Limits: 8 model turns, 40,000 tokens, 120 seconds, one repair per run; 400,000 tokens per owner per day; 30 messages per minute.
- Crash recovery and cancellation (a running step finishes and is recorded; nothing new starts).
- REST API under `/api/v1/agent/` (conversations, messages, workflows, approvals, settings).
- Model access: a small adapter for the Anthropic Messages API plus a deterministic fake used in all tests.

### Limitations
- The Anthropic adapter was written from the public API shape and tested against a stubbed transport only; this sandbox cannot reach the API. Set `ANTHROPIC_API_KEY` and `AGENT_LLM_PROVIDER=anthropic`, then run one real conversation before relying on it.
- Until configured, runs fail cleanly with `llm_unavailable`.
- No streaming; clients poll the workflow.
- Check the provider's data-retention terms before sending real financial data.
- The dashboard "activity" card still reports not available (planned with notifications in Phase 8).

## Phase 6 - Integrations, Google OAuth, Gmail read: APPROVED (2026-11-17)

Provider: Google (planning-pack assumption A1; your answer to Q1 was never given, tell me if you want Microsoft). SMS sender id MPESA recorded.

| Check | Result |
|---|---|
| ruff lint / format | clean |
| mypy (strict, incl. tests) | clean |
| Tests | 1196 passed |
| Coverage | 95% |
| OpenAPI drift (`--fail-on-warn`) | clean |
| bandit | clean (3 false positives annotated with nosec B105) |
| pip-audit | no known vulnerabilities |
| deploy-check | no issues (2 silenced) |

### Delivered (docs/05 section 11, docs/06 section 6, docs/07 Phase 6 notes, ADR-012, runbook google-oauth-setup)
- Sealed storage (AES-256-GCM, per-row context, key rotation) for tokens and mail subjects; production refuses to start without `FIELD_ENCRYPTION_KEYS`.
- Google OAuth with single-use state and PKCE, offline access, scope check, reconnect-needed handling, and disconnect that always deletes tokens and cached mail.
- Gmail metadata sync by history cursor: resumes after interruption, recovers from an expired cursor, backs off with jitter when Google is unavailable (integration shows degraded, nothing lost), honours Retry-After.
- Mail metadata with explainable rule-based classification (category, important, needs reply). Bodies are never stored; subjects are sealed; senders are keyed hashes.
- API: connect, callback, list, disconnect, sync-now, mail message list. Dashboard email card is live.
- Agent tools `mail_list_recent` and `mail_read_message` (read-only, `mail.read` permission off until you grant it, results treated as untrusted).
- Scenarios 3, 10 and (with real mail path) 7 now have named tests; scenarios 6, 7, 11, 15 from Phase 5 are now marked in the matrix too (I had left them unticked).

### Limitations
- The Gmail and OAuth HTTP clients were written from Google's documented REST shapes and tested against a stub only; this environment cannot reach Google. Your first real connection is their live test.
- Google's quota page was not reachable, so quota figures are unverified (design is far below per-user limits for one mailbox).
- While your Google consent screen is in Testing status, refresh tokens have been reported to expire after 7 days; reconnect when the dashboard says so (runbook section 4).
- Polling only (about 5 minutes); push notifications arrive with Phase 8 (ADR-012).
- No command yet to re-seal old values after a key rotation (runbook section 3).
- Phone-activity data is still hashed rather than sealed.
- Full sync lists the newest 200 inbox messages; the email card says counts cover recent synced messages, not the whole mailbox.

## Phase 7 - Calendar: APPROVED

Provider: Google Calendar (same connection model as Gmail; mail and calendar are separate connections).

| Check | Result |
|---|---|
| ruff lint / format | clean |
| mypy (strict, incl. tests) | clean |
| Tests | 1272 passed |
| Coverage | 94% |
| OpenAPI drift (`--fail-on-warn`) | clean |
| bandit | clean |
| pip-audit | no known vulnerabilities |
| deploy-check | no issues (2 silenced) |

### Delivered (docs/05 section 12, docs/06 section 7, docs/07 Phase 7 notes, ADR-013, runbook section 6)
- Calendar sync by window reconciliation (14 days back, 90 ahead): changed events rewritten, vanished events removed, interrupted runs change nothing, provider outages back off and show as degraded.
- Time zones and repeats handled by the provider's expansion; all-day events stored as local midnights in your zone; days are your local days (clock changes covered).
- Conflict detection and day or week summaries (busy minutes, conflicts, free windows 09:00 to 17:00, stated assumptions). API: `GET /calendar/events`, `GET /calendar/summary`.
- Agent tools: three reads and `calendar_create_event`, `calendar_update_event`, `calendar_cancel_event`. Writes wait for a tap, the approval text names the event, the time and any overlap, no invitation is ever sent, events with guests or organized by others are never touched, and a changed event is refused rather than overwritten. Neither `calendar.read` nor `calendar.write` is granted until you grant it.
- Scenario 12 passes: a retried create makes exactly one event, including when the first response was lost.
- Defect fixed in the Phase 5 executor: an approved action was refused when the model omitted optional arguments (the approval hash included defaults, the execution check did not). It affected any tool with optional arguments; the existing finance tool has none, which is why earlier tests missed it.
- M-PESA: your second batch of six messages (received from a person and from a business, Fuliza partial and full repayment, paybill with a long account name, send with a fee) all parse; added as regression tests. Remaining unsupported layouts: withdrawals and airtime purchases.

### Limitations
- The Google Calendar client is tested against a stub only (this environment cannot reach Google); your first real calendar connection is its live test. Enable the Calendar API and add the `calendar.events` scope first (runbook section 6).
- Events beyond 90 days ahead are not synced.
- Polling only (about 5 minutes); push arrives with Phase 8.
- Guests, invitations and responses are out of scope: events with guests can only be changed in your calendar app.
- Changing a repeating event of your own changes that single occurrence only; changing a whole series is not offered through the assistant.

## Phase 8 - Events and notifications: APPROVED

| Check | Result |
|---|---|
| ruff lint / format | clean |
| mypy (strict, incl. tests) | clean |
| Tests | 1403 passed |
| Coverage | 94% |
| OpenAPI drift (`--fail-on-warn`) | clean |
| bandit | clean |
| pip-audit | no known vulnerabilities |
| make check | green |

### Delivered (docs/05 section 13, docs/06 section 8, docs/07 Phase 8 notes, ADR-014, runbooks/push-setup.md)
- Event ingestion with dedup (repeats counted and dropped), importance rules, notification planner (preferences, quiet hours, grouping), held notifications that merge.
- Push delivery per device with retry and backoff, status tracking, token cleanup, recovery sweep and reconcile job; APNs interface only.
- Gmail Pub/Sub webhook (shared-secret token) as a sync trigger.
- Sources wired: important mail, calendar starting soon, integration needs reconnecting (once a day), approval pending.
- API: `/notifications`, `/notifications/{id}/ack`, `/notification-preferences`, `/devices/{id}/push-token`, `/webhooks/google-pubsub`.
- Scenarios 1 (server side), 4, 5, 13, 18 pass.

### Limitations
- FCM client and the Pub/Sub webhook are tested against stubs only (no Google access here).
- Webhook uses a shared secret; Google OIDC token verification and `users.watch` registration are not implemented (need hosting, your Q5 answer).
- APNs is an interface only.
- Delivery is at-least-once; the collapse key limits duplicates on a device.
- Push text is generic by design (no subjects or titles).
- `calendar.conflict` events are not emitted yet (the rule exists).
- Quiet hours are one window per owner.
- The first full sync never notifies.
- Dashboard activity card still not available.
- Still unsupported M-PESA layouts: withdrawals and airtime (send examples).
- Fixed a Phase 7 test that depended on the wall clock (it would have failed after 2026-11-18).

## Phase 9 - Advisor: APPROVED (2026-11-24, by your "proceed")

| Check | Result |
|---|---|
| ruff lint / format | clean |
| mypy (strict, incl. tests) | clean |
| Tests | 1543 passed |
| Coverage | 94% |
| OpenAPI drift (`--fail-on-warn`) | clean |
| bandit | clean |
| pip-audit | no known vulnerabilities |
| make check | green |

### Delivered (docs/05 section 14, docs/06 section 9, docs/07 Phase 9 notes, ADR-015)
- Recurring-charge detection with evidence, cadence, monthly equivalent and confidence.
- Unusual-spend detection against the owner's own history, with a clear "not enough history" result.
- Budgets (overall or per category, sub-categories included) with status and a labelled pace projection.
- Recommendation objects that must carry data, assumptions, impact range, trade-offs, uncertainty and tracking; lifecycle new, accepted, rejected, expired; 30 day outcome measurement; rejected subjects hidden for 90 days.
- What-if scenarios (reduce a category, cancel a recurring charge, change income, add an expense).
- Five read-only assistant tools; daily refresh and six-hourly outcome jobs.
- API: `/finance/budgets` (+ `/status`), `/advisor/recurring`, `/advisor/anomalies`, `/advisor/recommendations` (+ refresh, accept, reject), `/advisor/scenarios`.

### Limitations
- Thresholds are conservative starting values, not tuned on your real history; expect to adjust after a few weeks of data.
- Recurring detection needs three charges at a steady interval; one-off annual charges are not found.
- Purchase-level anomalies appear in the API but do not create recommendations.
- Impact figures are estimates; outcomes show what happened, not what caused it.
- Budget notifications (for example "80% used") are not wired into the Phase 8 notifier yet.
- Dashboard activity card was unavailable in this phase; delivered in Phase 10.
- Still unsupported M-PESA layouts: withdrawals and airtime (send examples). Hosting choice (Q5) still needed before Phase 14.
- Fixed in passing: the Phase 8 acceptance matrix wrongly marked scenario 16 (social publishing, Phase 13) as passing.

## Phase 10 - Web client: APPROVED (2026-11-26, by your "proceed")

| Check | Result |
|---|---|
| Backend: ruff, mypy (strict), bandit, pip-audit, OpenAPI drift | clean |
| Backend tests / coverage | 1557 passed / 94% |
| Web: eslint, tsc strict, API-type drift, production build | clean |
| Web unit and component tests (Vitest, mocked API with msw) | 53 passed |
| Web end-to-end (Playwright, Chromium, mocked API) | 5 passed |
| make check (backend) | green |

### Delivered (web/README.md, ADR-016, docs/06 stream and activity)
- `web/`: login, dashboard (spending, calls, messages, email, activity cards with range selector), chat with live workflow updates, approvals (hash echo, tainted warning, expiry), integrations (Google connect with URL validation, sync, disconnect), notifications and notification preferences, settings and privacy (agent permissions, devices, purge phone records with typed confirmation).
- Backend additions: SSE endpoint `GET /agent/workflows/{id}/stream`; dashboard activity card (pending approvals, unread notifications by priority, active workflows).
- `infra/nginx/jarvis.conf` (CSP, SSE settings), CI `web` job, `make web-check`, `make web-e2e`.

### Limitations
- Tests use a mocked API only; the web client has not been run against the real backend end to end, and not in a real browser session with real Google OAuth.
- `infra/nginx/jarvis.conf` and the CI `web` job have never been run (nginx is not installed here; GitHub CI has never run).
- No token-by-token streaming; the answer appears when the run reaches a new state.
- Budgets, recurring charges, recommendations and scenarios (Phase 9) have an API but no web screens yet.
- No transaction list, import or finance management screens (not in the Phase 10 backlog).
- Refresh token lives in `sessionStorage` (ADR-016 trade-off); TOTP two-factor is optional and added after Phase 14 (see the MFA section).
- No accessibility audit beyond semantic markup and labelled controls; no cross-browser run (Chromium only).

## Phase 13 - Social media (Facebook Page): APPROVED (2026-11-27, by your "proceed")

Built out of order: Phases 11 (Flutter) and 12 (voice) need a toolchain this workspace cannot download, so you chose to do 13 and 14 first.

| Check | Result |
|---|---|
| Backend ruff, strict mypy, bandit, pip-audit, OpenAPI drift | clean |
| Backend tests / coverage | 1729 passed / 95% (social: 142 tests; agent social tools: 12) |
| Safety rules mutation-checked (send non-queued, unknown reported as failed, no hash check, no tamper check, retry of uncertain, no daily cap) | each mutant killed by a test |
| Web: lint, strict tsc, API-type drift, build | clean |
| Web unit and component tests / end-to-end | 68 passed / 6 passed |
| make check (backend) | green |

### Delivered (ADR-017, docs/runbooks/social-setup.md, docs 05 section 15, 06 section 10)
- `apps/social`: connect a Facebook Page (OAuth with single-use state, Page choice, sealed token), draft, approve (hash echo), publish, cancel, reconcile, resolve, analytics (reactions, comments, shares with fetch time).
- Publishing only after an approval of the exact Page, text and link; DB CHECK; send re-verifies the hash; at most once per approval; unknown outcomes are `uncertain`, never retried, reconciled against the Page.
- Assistant tools `social_list_posts`, `social_analytics`, and the single allow-listed outbound tool `social_publish_post` (own grant `social.write`, off by default; approval each time; not startable by voice).
- Web Social screen; notifications for failed, uncertain and reconnect-needed.

### Limitations
- The Facebook adapter has never run against the live service (this environment cannot reach it); the first real connect, post and reconcile is its live test (runbook section 3). The Graph version v26.0 and the claim that development-mode apps can post to Pages you administer without App Review come from secondary sources.
- Platform choice: Facebook Page, confirmed by you on 2026-12-01.
- A post that appears on the Page more than 10 minutes after an unknown outcome could be duplicated if you then retry.
- The Page token cannot be revoked at Meta from here; remove the app in Facebook's Business Integrations settings.
- No comments, messages, scheduling, images or reach and impressions.
- No dedicated rate or abuse monitoring beyond the 10 per day cap.
- Phases 11 and 12 are not started.

## Phase 14 - Hardening, performance, deployment: APPROVED (2026-12-01, by your "proceed")

| Check | Result |
|---|---|
| `make check` (ruff, format, strict mypy 546 files, migrations, tests, bandit, pip-audit) | exit 0 |
| Backend tests / coverage | 1742 passed / 95% (6 soak tests, 7 ops tests added) |
| Soak suite repeated 10 times in a row | 10 of 10 green |
| `check --deploy` with production settings | no issues |
| Web: lint, strict tsc, type drift, build / unit / end-to-end | clean / 68 passed / 6 passed |
| shellcheck 0.11 on all scripts; `systemd-analyze verify` | clean; only "install path does not exist here" |

### Delivered
- Concurrency soak tests (`backend/tests/soak`): real threads against real PostgreSQL for duplicate side effects. They found one real race (concurrent replays of one assistant step hit a unique constraint instead of returning the first post); fixed in `create_from_approval`. No duplicate was ever produced.
- Load test and seed script (`scripts/`), results in `docs/PERFORMANCE.md`: overall p95 about 300 ms, 0 errors, 8 users, 50k transactions, 2 shared vCPU. Valid for that workload only.
- Backup (`pg_dump` + age + checksum, retention), restore with verification, and a drill: counts and sums matched, audit trigger intact, tampered file and live-name restore refused.
- Deploy and rollback scripts (checksum, virtualenv per release, `check --deploy`, backup, migrate, atomic symlink switch, readiness gate, automatic rollback), `scripts/build_release.sh`, systemd units, TLS nginx config, env template, runbooks (deploy, restore, incident). Drilled locally including a deliberately broken release.
- `manage.py ops_report` (queue depth, stuck workflows and posts, stuck notifications, stale syncs, reconnect needed, backup age) with exit codes for cron alerts; `infra/monitoring/README.md`.
- Final threat verification T01 to T25 with named tests (docs/07), release thresholds (docs/RELEASE_THRESHOLDS.md), acceptance matrix updated.
- Fixed the load script and the deploy scripts as the drills exposed faults (custom ranges silently falling back to "today"; rollback choosing a failed release; a leftover half-built release after a failed deploy).

## MFA (TOTP) - delivered after Phase 14 (your decision, 2026-12-02): AWAITING APPROVAL
- Backend: `MfaCredential` and `MfaRecoveryCode` (migration `accounts.0002_mfa`); `services/mfa.py` (RFC 6238 with the standard library, replay protection under a row lock, separate lockout, 10 single-use recovery codes stored as digests, secret sealed per owner); login returns 202 with a short-lived challenge when the factor is on; endpoints `/auth/mfa`, `/enroll`, `/confirm`, `/verify`, `/recovery-codes`, `/disable`; `manage.py reset_mfa --email ... --yes` for a lost authenticator.
- Web: login code step, Settings section (set up, confirm, recovery codes shown once, replace codes, turn off). Setup shows the key and an `otpauth://` link, not a QR image (no new dependency).
- Tests: 53 backend tests added (1795 pass, coverage 95%), 7 web unit tests, 1 e2e scenario; found and fixed two bugs in my own first draft through them (inverted pending-enrolment filter, crash on non-ASCII digits).
- Verified over real HTTP: `scripts/mobile_reference_client.py` with `APP_TOTP_SECRET` completes the whole sequence against a live server with the factor on.
- Docs: ADR-019, docs/06, 07 (T01), 05, runbook `incident.md`, mobile handoff, RELEASE_THRESHOLDS.
- Limits: optional (you must turn it on); no QR image; not tried with a real authenticator app; a code from the step used to confirm enrolment is spent, so wait 30 s before your first sign-in.

### Limitations, whole project (read these before going live)
- TOTP is optional and off until you enrol in Settings. Turn it on before the service is reachable from the internet. Not tried with a real authenticator app (the algorithm matches the RFC 6238 vectors). The Android app must implement the 202 login step.
- Nothing has run on a real VPS, behind real nginx, or under real systemd. `nginx -t` was never run (nginx unavailable). Expect small fixes on first deploy.
- Rollback restores code, not schema; migrations must stay backward compatible (runbook).
- No live provider has been called: Google, Facebook, FCM and the model provider are all unverified, so cost per agent task is unmeasured and T19 (provider retention terms) is not reviewed.
- Performance numbers come from a shared 2 vCPU container with one user's data; the agent endpoints were not load tested.
- No error tracking, metrics dashboards or log shipping; alert delivery for `ops_report` is yours to wire up.
- Off-host copy of backups and the offline private key are manual. Losing the key loses every backup.
- Acceptance scenarios 2 and 14 are not met (Phases 11 and 12 blocked by the toolchain).
- gitleaks is not installed; a pattern scan was clean. CI workflows have still never run on GitHub; no git repository.

## Deviations from the Phase 0 design (docs/05 sections 7 and 8)
- MFA/TOTP was deferred from Phase 14 and built afterwards on your decision of 2026-12-02 (ADR-019); the `users.mfa_enabled` flag was replaced by two tables.
- Push tokens (Phase 8) and field encryption (Phase 6) are now implemented.
- Audit log cannot be purged (append-only by design); there is no retention policy for it yet.
- Phase 3: `posted_on` and `has_time` added to transactions; unique fingerprint is a partial index over live rows; `category_rules` and `idempotency_keys` tables added; budgets, goals, recurring, receipts, recommendations and SMS tables deferred to Phases 4 and 9; CSV only (no XLSX yet).

## Known defects and limitations
- Identical statement rows with no reference collapse into one on import (docs/05 section 8). Statements with a reference column are unaffected.
- Amounts, dates, kind and account on a transaction cannot be edited; delete and re-enter. Intentional, keeps the audit trail honest.
- Reports do no currency conversion; other-currency accounts are excluded with a warning.
- Rules are applied at import time only; changing rules does not recategorize existing rows (no bulk recategorize endpoint yet).
- Text fields beginning with `=`, `+`, `-`, `@` are stored as-is; any future export must neutralize them (threat T22).
- Phase 4: only the four observed SMS layouts are parsed (docs/09). Received money, withdrawals, airtime and Fuliza repayments arrive as `unparsed`; because text is not stored, they must be re-uploaded under new record ids once supported.
- Phase 4: Fuliza outstanding balance and due date are parsed but not yet stored; there is no Fuliza debt card.
- Phase 4: call counterpart names and numbers are not recoverable (hash only) until field encryption lands in Phase 6.
- Phase 4: nothing here has run against a real Android device; the collector itself is Phase 11, so uploads are tested only through the API.
- Clients must serialize refresh calls (Phase 2 limitation). Lockout can be triggered by anyone who knows the owner's email (documented trade-off).
- CI workflows have never run on GitHub; no git repository initialized; dependencies are pinned but not hash-locked.
- Local test environment: Postgres role `jarvis` with a local-only password (not committed).

## Open questions (defaults assumed, docs/00-discovery.md section 8)
Q1 assumed Google (Phase 6 built on it). SMS sender id confirmed as MPESA. Q5 (hosting) before Phase 14. Still wanted: examples of the unsupported templates listed in docs/09 (withdrawals, airtime). Received money and Fuliza repayment were confirmed by your samples on 2026-11-17.

## Decisions
ADR-001 to ADR-016: see the Status line in each file; confirm to mark them Accepted; mark Accepted when you confirm.

## Project plan: 15 phases (0 to 14), about 100 engineering days
0 Planning and scaffold (done) | 1 Backend foundation (done) | 2 Auth, devices, audit (done) | 3 Finance core (done) | 4 Phone activity ingest and dashboard API (complete) | 5 Agent core | 6 Integrations, Google OAuth, Gmail read (done) | 7 Calendar (complete) | 8 Events and notifications | 9 Advisor (done) | 10 Web client (complete) | 11 Flutter app and Android collector (blocked: toolchain) | 12 Voice (blocked: toolchain) | 13 Social media (done) | 14 Hardening, performance, deployment (complete)

## Phases 11 and 12: handoff to your machine (your choice on 2026-12-01)
`docs/mobile/PHASE11_FLUTTER_HANDOFF.md` (app and Android collector) and `docs/mobile/PHASE12_VOICE_HANDOFF.md`; `scripts/mobile_reference_client.py` runs the client-side contract against a live backend (all behaviours held). Voice needs backend STT/TTS endpoints that do not exist yet; they wait for your provider choice.

## Next recommended action
Build Phase 11 on your machine from the handoff and send back failures. Answer hosting (single VPS default, budget, domain, monthly model cap) for a real first deploy and live-provider checks; send M-PESA samples (withdrawals, airtime/data, deposits and reversals, Pochi/till, M-Shwari/KCB); turn on MFA in Settings and try it with your authenticator app; pick STT/TTS provider(s) so the Phase 12 backend can be built here.
