# Acceptance Matrix

Maps the 18 pre-release scenarios (master prompt section 11) to the phase that implements them and the test that proves them.
Status values: NOT STARTED, IN PROGRESS, PASSING (test exists and passes), VERIFIED (also exercised on target hardware or live provider sandbox).
Update at the end of every phase. A scenario is never marked PASSING without a named test.

| # | Scenario | Phase | Expected behavior | Test | Status |
|---|---|---|---|---|---|
| 1 | Phone app closed when important email arrives | 8 | Backend sync detects it and sends push; delivery status recorded | apps/events/tests/test_scenarios.py, apps/notifications/tests/test_delivery.py, apps/events/tests/test_api.py | PASSING (server side; live FCM unverified) |
| 2 | Device loses connectivity temporarily | 11 | Client retries with backoff, no duplicate sends, resyncs on reconnect | Server half: `Idempotency-Key` replay tests and `tests/soak`. Client half needs the Flutter app | NOT MET (blocked: Phase 11 toolchain) |
| 3 | Email provider unavailable | 6 | Sync backs off with jitter, integration shows degraded, no data loss | `apps/mailbox/tests/test_sync.py::test_scenario_3_provider_outage_backs_off_degrades_and_loses_nothing`, `test_rate_limit_retry_after_is_honoured`, `test_backoff_is_exponential_capped_jittered` | PASSING |
| 4 | Webhook delivered multiple times | 8 | Single event processed, duplicates counted and dropped | apps/events/tests, apps/notifications/tests | PASSING |
| 5 | Background task interrupted | 8 | Task redelivered, idempotent, no duplicate side effect | apps/events/tests, apps/notifications/tests | PASSING |
| 6 | LLM returns malformed structured output | 5 | Validation fails, one repair retry, then failed with visible reason | `apps/agent/tests/test_orchestrator.py::test_bad_model_output_is_repaired_once`, `test_invalid_arguments_repair_succeeds`, `test_unknown_tool_gets_one_repair_then_fails` | PASSING |
| 7 | Malicious email with prompt injection | 5 (mail source 6) | No unauthorized tool call; content treated as data | `tests/security/test_prompt_injection_corpus.py` (12 payloads in tool data) and `apps/agent/tests/test_mail_tools.py::test_scenario_7_a_malicious_email_cannot_cause_an_unauthorized_action` (real mail path) | PASSING |
| 8 | Finance CSV contains duplicates | 3 | Duplicates skipped and reported; re-import adds zero rows | `apps/finance/tests/test_api.py::TestImports::test_scenario_8_reimporting_the_same_file_adds_nothing`, `test_services.py::test_concurrent_imports_of_one_file_store_each_row_once` | PASSING |
| 9 | Transaction import has invalid amounts | 3 | Row rejected with reason; batch policy respected | `test_api.py::TestImports::test_scenario_9_invalid_amounts_are_rejected_per_row_under_partial`, `test_atomic_policy_stores_nothing_when_any_row_is_bad` | PASSING |
| 10 | User revokes OAuth access | 6 | Integration revoked, tokens deleted, sync stops, audit entry | `apps/integrations/tests/test_credentials.py::test_scenario_10_revoking_access_deletes_tokens_stops_sync_and_is_audited`, `test_tokens_are_deleted_even_when_the_provider_cannot_revoke` | PASSING |
| 11 | User attempts action without permission | 5 | Policy denies; audit entry; clear message | `apps/agent/tests/test_orchestrator.py::test_write_without_permission_is_denied_before_any_approval`, `apps/agent/tests/test_mail_tools.py::test_without_the_grant_the_tool_is_denied` | PASSING |
| 12 | Calendar event creation retried | 7 | Exactly one event created | `apps/scheduling/tests/test_services.py::test_scenario_12_retry_with_the_same_key_creates_no_duplicate`, `test_a_lost_response_is_recovered_by_the_retry`; through the approval flow `apps/agent/tests/test_calendar_tools.py::test_approved_create_makes_one_event_even_if_run_twice` | PASSING |
| 13 | Notification provider temporarily unavailable | 8 | Retry with backoff; status visible; no duplicate on recovery | apps/events/tests, apps/notifications/tests | PASSING |
| 14 | User switches mobile to desktop mid-task | 10, 11 | Task state and conversation visible on both devices | State is server side and the web client shows it (`web/tests/unit/chat.test.tsx`); the mobile half does not exist | NOT MET (blocked: Phase 11 toolchain) |
| 15 | AI request exceeds timeout | 5 | Cancelled, workflow failed, no tool executed | `apps/agent/tests/test_orchestrator.py::test_provider_failures_fail_the_workflow_with_a_note` (llm_timeout), `test_deadline_budget` | PASSING |
| 16 | Social publishing fails | 13 | Reported as failed, not published, safe retry available | `apps/social/tests/test_publish_idempotency.py::test_a_refusal_is_reported_as_failed_not_published`, `::test_failed_post_can_be_approved_again_and_then_publishes_once` | PASSING (fake platform; live service not tested) |
| 17 | Financial calculation hits missing data | 3 | Report flags missing records; no estimate presented as fact | `test_api.py::TestImports::test_scenario_17_missing_data_is_flagged_in_the_report`, `apps/finance/tests/test_reports.py` | PASSING |
| 18 | App restarts with background jobs pending | 8 | Pending jobs resume; no loss, no duplication | apps/events/tests, apps/notifications/tests | PASSING |

## Phase 1 foundation requirements (not part of the 18)

| Requirement | Test | Status |
|---|---|---|
| Exact money arithmetic, no floats (SRS-FIN-01 foundation) | `apps/common/tests/test_money.py` (includes hypothesis property tests) | PASSING |
| Standard error envelope with request id (API contracts section 1) | `apps/common/tests/test_errors.py` | PASSING |
| Request ID middleware (X-Request-ID) | `apps/common/tests/test_middleware.py` | PASSING |
| Cursor pagination | `apps/common/tests/test_pagination.py` | PASSING |
| Health endpoints, no detail leak (`/health/live`, `/health/ready`) | `apps/common/tests/test_health.py` | PASSING |
| Structured logging | `apps/common/tests/test_logging.py` | PASSING |
| Env config and settings (secure defaults) | `tests/test_config_env.py`, `tests/test_settings.py` | PASSING |
| Celery wiring | `tests/test_celery_wiring.py` | PASSING |
| OpenAPI generation is valid and drift-free | `tests/test_openapi.py` | PASSING |

## Phase 2 requirements (authentication, devices, audit)

| Requirement | Test | Status |
|---|---|---|
| SRS-SEC-01 refresh tokens rotate; reuse revokes the session | `apps/accounts/tests/test_refresh_api.py` (includes concurrent refresh of one token succeeding exactly once) | PASSING |
| SRS-SEC-03 foreign owner's object returns 404; anonymous returns 401 | `tests/security/test_idor_harness.py` (every `OwnedModel` must be registered) | PASSING |
| SRS-SEC-04 audit log append-only | `apps/audit/tests/test_append_only.py` (Python layer and database trigger) | PASSING |
| SRS-SEC-05 rate limiting on auth endpoints | `apps/accounts/tests/test_login_api.py` (IP throttle, spoofed header, lockout), `test_refresh_api.py` | PASSING |
| T01 unknown email indistinguishable from wrong password | `apps/accounts/tests/test_login_api.py` | PASSING |
| Audit never stores passwords, tokens or raw attempted emails | `test_login_api.py`, `apps/audit/tests/test_recorder.py` | PASSING |
| Production refuses a short JWT signing key | `tests/test_settings.py` | PASSING |
| Revoked device loses access on the next request | `apps/accounts/tests/test_authentication.py`, `apps/devices/tests/test_devices_api.py` | PASSING |

## Phase 3 requirements (finance core)

| Requirement | Test | Status |
|---|---|---|
| SRS-FIN-01 integer minor units, no float; sign fixed by kind (also enforced by a database CHECK) | `apps/finance/tests/test_models.py`, `test_domain.py`, `apps/common/tests/test_money.py` | PASSING |
| SRS-FIN-02 fingerprint dedup within a file and against stored rows, including concurrent imports | `test_fingerprint.py`, `test_api.py::TestImports`, `test_services.py` | PASSING |
| SRS-FIN-03 per-row rejection with reason; `partial` stores valid rows, `atomic` stores nothing | `test_csv_importer.py`, `test_api.py::TestImports` | PASSING |
| SRS-FIN-04 transfers excluded from totals by default, included only by owner policy | `test_calculators.py` (hypothesis properties), `test_api.py::TestPolicyAndReports` | PASSING |
| SRS-FIN-05 report object (period, currency, accounts, exclusions with reasons, definitions, assumptions, reconciliation, data_as_of, warnings) | `test_reports.py`, `test_api.py::TestPolicyAndReports` | PASSING |
| Categorization is deterministic and independent of database row order | `test_categorization.py` (hypothesis plus regression for the tie-break) | PASSING |
| Idempotency-Key: replay, conflict on different body, nothing stored on failure, concurrent race | `apps/common/tests/test_idempotency.py`, `test_api.py` (imports and manual create) | PASSING |
| Every finance model is covered by the cross-owner (IDOR) harness | `tests/security/test_idor_harness.py` | PASSING |
| Import audit entries contain counts and a file hash, never row data | `test_api.py::TestImports::test_audit_entry_never_contains_row_data` | PASSING |
| Oversized, binary or malformed uploads are refused cleanly (400 with reason, 413 above the hard limit), never a 500 | `test_api.py::TestImports` | PASSING |

## Phase 4 requirements (phone activity and dashboard)

| Requirement | Test | Status |
|---|---|---|
| SRS-PHN-01 uploads are idempotent via (device, source_record_id) and the Idempotency-Key | `apps/phonelog/tests/test_api.py::TestCallUpload` (resend with a new key creates nothing, replay returns the first response, same id on two devices is two records), `test_models.py` | PASSING |
| SRS-PHN-02 pausing sets a server flag and uploads are refused while paused or off | `test_api.py::TestUploadGate`, `TestCollectionSettings` | PASSING |
| FR-PHN-003 opt-in, pause and purge; purge needs explicit intent and never touches finance data | `test_api.py::TestPurge`, `TestRetention` | PASSING |
| Numbers are stored only as keyed hashes; SMS text is never stored | `test_hashing.py`, `test_api.py::TestCallUpload::test_numbers_are_hashed_and_never_stored`, `TestFinancialSms::test_message_text_is_never_stored_anywhere` | PASSING |
| SRS-FIN-06 parser accepts allowlisted senders and known templates only; unknown templates counted as unparsed | `test_mpesa_parser.py`, `test_api.py::TestFinancialSms` | PASSING |
| Parser cannot be slowed or confused by hostile input | `test_mpesa_parser.py` (hypothesis, unicode lookalikes, size-limit timing) | PASSING |
| SMS-sourced transactions are unverified until a statement import confirms them (T14) | `test_api.py::TestFinancialSms::test_a_statement_import_verifies_matching_sms_rows` | PASSING |
| SRS-DSH-01 daily boundaries use the owner's timezone (including 23 and 25 hour days) | `apps/dashboard/tests/test_timezones.py`, `test_calls.py`, `test_messages.py`, `test_spending.py` | PASSING |
| SRS-DSH-02 spend by merchant, category, account and day each equal the total; gaps appear as explicit buckets | `test_spending.py`, `apps/finance/tests/test_breakdown.py` (hypothesis) | PASSING |
| SRS-DSH-03 every card states availability, source and data_as_of; unavailable cards carry no numbers | `apps/dashboard/tests/test_api.py::test_every_card_states_availability_source_and_freshness`, `test_email.py` | PASSING |
| Dashboard spend equals the monthly report for the same period | `test_spending.py::test_dashboard_total_equals_the_monthly_report_for_the_same_period` | PASSING |
| Dashboard totals equal independently computed ground truth on 12 months of data | `tests/performance/test_dashboard_twelve_months.py` | PASSING |
| Query count does not grow with data volume; latency bounded | same file (queries: summary 10, spending 6, calls 3, messages 3) | PASSING |
| Cache invalidates on every write path and never crosses owners; an outage degrades to computing | `apps/dashboard/tests/test_cache.py` | PASSING |
| iOS, web and desktop can read the dashboard; only Android can upload (FR-PHN-004) | `dashboard/tests/test_api.py`, `phonelog/tests/test_api.py::TestUploadGate` | PASSING |


## Phase 5 requirements (agent core)

| Requirement | Evidence | Status |
|---|---|---|
| SRS-AGT-01 every tool call is validated against its input schema; unknown tools and extra arguments are refused and never executed | `apps/agent/tests/test_orchestrator.py` (unknown tool, invalid and extra arguments, repair once then fail), `test_tool_registry.py`, `tests/security/test_prompt_injection_corpus.py::test_tools_that_do_not_exist_are_never_executed` | PASSING |
| SRS-AGT-02 policy is a pure function of tool, arguments and context; it never reads model text | `test_policy.py` (incl. property tests) | PASSING |
| SRS-AGT-03 text from outsiders reaches the model only as escaped, wrapped data; a context that read such data is marked tainted and the approval says so | `test_untrusted.py`, `tests/security/test_prompt_injection_corpus.py` (12 payloads, an obedient worst-case model) | PASSING |
| SRS-AGT-04 no mutating tool runs without an approval bound to the exact action (owner, workflow, step, tool, arguments) | `test_orchestrator.py::test_mutation_waits_for_approval_and_changes_nothing_until_approved`, `test_edited_step_after_approval_is_refused`, `apps/approvals/tests/test_services.py` | PASSING |
| Approvals are single use, expire, are decided only by the owner with a tap, and a voice request can only be approved by a tap | `apps/approvals/tests/test_services.py`, `apps/agent/tests/test_api.py` (approval flow), `test_prompt_injection_corpus.py::test_a_voice_request_can_only_be_approved_by_a_tap` | PASSING |
| Permissions are re-checked after approval; revoking `finance.write` while waiting blocks execution | `test_orchestrator.py::test_permission_revoked_while_waiting_blocks_execution` | PASSING |
| SRS-AGT-05 limits on turns, tokens, wall-clock time and repairs; a daily token cap per owner (T20) | `test_budgets.py`, `test_orchestrator.py` (turn, token, deadline), `test_api.py::test_daily_token_cap_returns_429` | PASSING |
| SRS-AGT-06 a worker crash is recovered: completed effects are recorded once, read-only steps re-run, uncertain changes go to `needs_review` | `apps/agent/tests/test_recovery.py`, `test_executor.py` (replay, key reuse) | PASSING |
| SRS-AGT-07 cancelling stops the workflow before the next model or tool call; an idle workflow stops at once and its approval is voided | `test_api.py::test_cancel_*`, `test_cancel_during_model_call_stops_before_any_tool_runs` | PASSING |
| Workflow state changes follow a fixed table; illegal moves are refused and audited | `test_state_machine.py`, `apps/workflows/tests/test_services.py` | PASSING |
| One run per conversation; leases stop two workers driving one workflow | `apps/workflows/tests/test_services.py`, `test_orchestrator.py::test_second_worker_cannot_drive_a_leased_workflow` | PASSING |
| Provider failures end the run with a clear note and no leaked detail | `test_orchestrator.py` (timeout, unavailable, crash), `test_llm_clients.py` | PASSING |
| Registry invariants: no tool whose name moves money or sends anything outward; changes need `.write` permission and a description | `test_tool_registry.py` (also run on `default_registry()`) | PASSING |
| Cross-owner access to conversations, workflows and approvals is hidden (404) | `tests/security/test_idor_harness.py` (new registry entries) | PASSING |


## Phase 6 requirements (integrations, Google OAuth, Gmail read)

| Requirement | Evidence | Status |
|---|---|---|
| OAuth uses a single-use state and PKCE (S256); only the hash of the state and the sealed verifier are stored; the owner comes from the state | `apps/integrations/tests/test_oauth_flow.py` | PASSING |
| Credentials are encrypted at rest (AES-256-GCM), bound to their row, rotatable | `apps/common/tests/test_secretbox.py`, `test_oauth_flow.py::test_connect_stores_sealed_tokens_and_uses_the_pkce_verifier` | PASSING |
| Only the minimum permission is requested (`gmail.readonly`) and a connection without it is refused (T09 scope manifest) | `test_oauth_flow.py::test_requested_permissions_are_exactly_gmail_read_only`, `test_missing_permission_is_refused` | PASSING |
| Token refresh happens once under a row lock; a lost grant marks the integration reconnect-needed and deletes the tokens | `apps/integrations/tests/test_credentials.py` | PASSING |
| Gmail sync is incremental, resumes from its cursor, recovers from an expired cursor, and a mid-run failure never skips data | `apps/mailbox/tests/test_sync.py` (partial run, mid-run failure, expired history) | PASSING |
| Mail bodies, sender addresses and subjects are not stored readable (subject sealed, sender keyed hash, body never stored) | `test_sync.py::test_nothing_readable_is_stored_for_subject_sender_or_body` | PASSING |
| No token, code, verifier, secret or subject reaches the logs | `test_sync.py::test_no_token_code_or_verifier_ever_reaches_the_logs` | PASSING |
| Mail tools are read-only, off by default (`mail.read`), and their results are wrapped as untrusted | `apps/agent/tests/test_mail_tools.py` | PASSING |
| Dashboard email card shows real counts, or says why it cannot | `apps/dashboard/tests/test_email_card.py` | PASSING |
| Cross-owner access to integrations and mail is hidden | `tests/security` (new registry entries), `apps/mailbox/tests/test_api.py` | PASSING |

## Phase 7 requirements (calendar)

| Requirement | Evidence | Status |
|---|---|---|
| Sync mirrors a rolling window (14 days back, 90 ahead): changed events rewritten, vanished events removed, nothing deleted by a truncated listing, an interrupted run changes nothing | `apps/scheduling/tests/test_sync.py` | PASSING |
| Repeating events arrive expanded by the provider and are stored as one row per occurrence, with exceptions and moved occurrences following the provider | `test_sync.py::test_repeating_event_occurrences_are_separate_rows` | PASSING |
| Time zones: all-day events are local midnights in the owner's zone, unknown zones fall back to the owner's, instants across a clock change are preserved, days are the owner's local days (23 to 25 hours) | `test_sync.py`, `test_api.py::test_range_uses_the_owners_local_days` | PASSING |
| Conflicts: back-to-back is not a conflict; all-day, free-marked, declined and zero-length events never conflict; busy time counts overlap once; free windows respect a minimum length | `apps/scheduling/tests/test_conflicts.py` | PASSING |
| Day and week summaries with busy minutes, conflicts, free windows (09:00 to 17:00 local, weekdays for a week) and stated assumptions | `test_api.py` | PASSING |
| Writes never invite anyone, never touch events with guests or events the owner did not organize, never touch all-day events | `test_services.py::test_events_with_guests_or_owned_by_others_are_not_changed`, `test_all_day_events_are_not_changed` | PASSING |
| Updates and cancels act only on the version the owner approved; a changed event fails with `event_changed` and nothing is written | `test_services.py::test_update_against_a_stale_version_writes_nothing`, `test_cancel_stale_version_deletes_nothing` | PASSING |
| Replays are safe: an applied update is `already_applied`, a cancel of a gone event is `already_gone` | `test_services.py` | PASSING |
| Calendar tools are off by default (`calendar.read`, `calendar.write`), writes need an approval that names the exact action and any overlap, reads are untrusted | `apps/agent/tests/test_calendar_tools.py` | PASSING |
| An approval is honoured when the model left optional arguments out (defect found and fixed in the Phase 5 executor) | `test_calendar_tools.py::test_approved_create_makes_one_event_even_if_run_twice` | PASSING |
| Cross-owner access to events is hidden | `tests/security` (registry entry), `test_api.py::test_other_owners_see_nothing`, `test_services.py::test_another_owner_cannot_touch_the_event` | PASSING |

## Phase 8 requirements (events and notifications)

| Requirement | Evidence | Status |
|---|---|---|
| A repeated event or webhook is processed once and the repeat is counted | `apps/events/tests/test_services.py`, `test_api.py` | PASSING |
| Push text is generic: no subject, sender, title or amount | `apps/events/tests/test_rules.py`, `test_scenarios.py` | PASSING |
| Quiet hours hold notifications; critical ones pass only if the owner allows it | `apps/notifications/tests/test_quiet_hours.py`, `test_planner.py` | PASSING |
| Held notifications merge; a backlog does not produce a burst | `test_services.py`, `apps/events/tests/test_scenarios.py` | PASSING |
| Delivery retries with backoff, honours Retry-After, drops dead tokens, and recovers after a crash | `apps/notifications/tests/test_delivery.py` | PASSING |
| Webhook rejects a wrong token (401), oversized bodies, and floods (120 per minute) | `apps/events/tests/test_api.py` | PASSING |
| Cross-owner access to notifications is hidden | `tests/security` (registry entries), `apps/notifications/tests/test_api.py` | PASSING |

## Phase 9 requirements (advisor)

| Requirement | Evidence | Status |
|---|---|---|
| Every recommendation contains data, assumptions, impact, trade-offs, uncertainty and a tracking method; an incomplete one is never stored (engine gate and a database CHECK) | `apps/advisor/tests/test_engine.py`, `test_models.py`, `test_services.py` | PASSING |
| Recurring charges are detected from steady interval and amount, with evidence; habits, erratic amounts, transfers, refunds and other currencies are not reported | `apps/finance/tests/test_recurring.py` | PASSING |
| Unusual spending is judged against the owner's own history (median and spread), needs history, and says when it lacks it | `apps/finance/tests/test_anomalies.py` | PASSING |
| Budget figures equal the monthly report's spending; projections are labelled and only shown from day 7 | `apps/finance/tests/test_budget_calc.py`, `test_budgets_api.py` | PASSING |
| What-if scenarios are hand-checked arithmetic with stated assumptions and a spread of past results; they cannot save more than is spent | `apps/advisor/tests/test_scenarios.py`, `test_api.py` | PASSING |
| Refresh never duplicates; a cause that disappears expires an unaccepted recommendation; a rejected subject stays hidden for 90 days | `apps/advisor/tests/test_services.py` | PASSING |
| Accept starts a 30 day window; the outcome (met, partial, not met, inconclusive) is measured once and audited | `test_services.py` | PASSING |
| Advisor tools are read only, default granted, results untrusted; the assistant cannot accept or reject | `apps/agent/tests/test_advisor_tools.py` | PASSING |
| Cross-owner access to budgets and recommendations is hidden | `tests/security` (registry entries), `test_api.py` | PASSING |

## Phase 10 requirements (web client)

| Requirement | Evidence | Status |
|---|---|---|
| Sign in, session survives reload via refresh token, sign out clears it | `web/tests/unit/auth.test.tsx`, `web/tests/e2e/app.spec.ts` | PASSING (mocked API) |
| Concurrent 401s trigger exactly one refresh; a failed refresh ends the session | `web/tests/unit/client.test.ts` | PASSING |
| Dashboard numbers equal the API figures exactly; unavailable cards show a reason, never zero | `web/tests/unit/dashboard.test.tsx`, `money.test.ts`, e2e test 1 | PASSING (mocked API) |
| Chat: send, live workflow updates, approval inline, answer shown; active-run conflict handled | `web/tests/unit/chat.test.tsx`, `sse.test.ts`, e2e test 3 | PASSING (mocked API) |
| Approval sends the echoed hash and a tap; tainted workflows warn; expiry shown | `web/tests/unit/approvals.test.tsx` | PASSING |
| Unexpected OAuth address is never opened | `web/tests/unit/integrations.test.tsx`, e2e test 4 | PASSING |
| Privacy controls: permissions, device revoke, purge needs typed confirmation | `web/tests/unit/settings.test.tsx` | PASSING |
| SSE stream: bounded, heartbeat, owner scoped, correct headers | `backend/apps/agent/tests/test_stream.py` | PASSING |
| Activity card counts pending approvals, unread notifications by priority, active workflows | `backend/apps/dashboard/tests/test_activity.py` | PASSING |
| Web client against the real backend and nginx | not run | NOT STARTED |

## Phase 13 requirements (social)
| Requirement | Evidence | Status |
|---|---|---|
| Publishing only after approval of the exact content | `test_nothing_is_sent_without_approval`, `test_text_changed_in_the_database_after_approval_is_never_sent`, `test_approval_needs_the_exact_hash`, DB CHECK test, e2e post flow | PASSING |
| Idempotent publish | `test_repeating_everything_never_sends_twice`, `test_replaying_the_step_creates_no_second_post` | PASSING |
| Unknown outcome is not reported as failed and is not retried | `test_a_lost_reply_is_uncertain_and_is_never_retried`, `test_a_worker_that_died_mid_send_...` | PASSING |
| Assistant publishes only with grant, approval, not by voice | `test_social_tools.py` | PASSING |
| Analytics never show zero for missing data | `test_metrics.py`, `social.test.tsx` | PASSING |
| Adapter against the live Facebook service | not run | NOT STARTED |

## Phase 14 requirements (hardening, performance, deployment)
| Requirement | Evidence | Status |
|---|---|---|
| Duplicate side effects under real concurrency | `backend/tests/soak/test_concurrency.py` (6 tests, 10 consecutive green runs) | PASSING |
| API p95 under 500 ms on a defined workload | `docs/PERFORMANCE.md`, `docs/perf/*.json`, `scripts/load_test.py` | PASSING for the stated workload (2 vCPU, shared) |
| Backup, restore, tamper and wrong-target refusal | `infra/backup/*.sh`; local drill recorded in `docs/runbooks/deploy.md` | VERIFIED locally; production host not tested |
| Deploy, automatic rollback on failed readiness, manual rollback | `infra/deploy/*.sh`; local drill recorded in `docs/runbooks/deploy.md` | VERIFIED locally; not on a VPS |
| systemd units valid | `systemd-analyze verify` (paths only) | PASSING (not started under systemd) |
| nginx TLS config | none (nginx not available) | NOT VERIFIED |
| Operational report and alerts | `apps/common/tests/test_ops.py` (7 tests), live run exit 0 | PASSING |
| Secret scan of the repository | pattern scan (AWS, private keys, Slack, GitHub, Anthropic, Google) found nothing; `pip-audit`, `bandit` in `make check` | PASSING |
| Threat model T01 to T25 verified with named tests | `docs/07-threat-model.md` "Phase 14 final verification" | PASSING except items listed there as residual |
