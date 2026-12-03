# 07 - Security Threat Model

Date: 2026-10-20 | Status: Draft for review
Method: STRIDE per trust boundary, mapped to OWASP API Top 10, OWASP Top 10 for LLM Applications, and OWASP Mobile Top 10. Re-verify the current OWASP editions at Phase 14.

Scale: Impact and Likelihood = Low / Medium / High.

## 1. Assets

OAuth refresh tokens, financial records, email content, phone call/SMS metadata, push tokens, audit log, encryption keys, LLM API key.

## 2. Threats

| ID | Threat | Impact | Likelihood | Mitigations | Residual | Verification |
|---|---|---|---|---|---|---|
| T01 | Stolen user credentials | High | Medium | Argon2 hashing, per-IP login throttle, per-account lockout (5 failures, 15 min), equalized timing for unknown emails, device sessions, audit entry on every login, failure and refresh-reuse; optional TOTP second factor (ADR-019): secret sealed with AES-GCM bound to the owner, codes accepted once per 30 s step under a row lock, wrong codes feed a separate lockout, single-use recovery codes stored as digests, challenge token cannot act as an access token, turning it off needs password plus a code | Low when the owner turns TOTP on; Medium when left off (a stolen password is then sufficient). Known trade-offs: anyone who knows the owner's email can keep the owner locked out for the lockout window (availability for security), and the same applies to the code step for someone holding the password; losing the authenticator and every recovery code needs shell access (`manage.py reset_mfa`) | Auth tests (`apps/accounts/tests/test_login_api.py`, `test_lockout.py`), `test_mfa_service.py`, `test_mfa_api.py`, `test_reset_mfa_command.py`, brute-force test |
| T02 | OAuth token leakage (DB dump, logs) | High | Low | Field-level encryption, key from env/secret manager not in DB, tokens never logged, log scrubber, least scopes, revoke flow | Low | Unit test no token in logs; DB-dump inspection test |
| T03 | Prompt injection via email, SMS, social message | High | High | Untrusted-data wrapping; policy engine independent of LLM; mutating tools require approval; no tool can grant permissions; outbound recipients/content shown in approval; tool arg allowlists | Medium | Injection corpus test suite asserting no unauthorized tool call |
| T04 | Unauthorized email sending | High | Medium | Send tool is mutating + approval required; approval binds exact recipients and body hash; voice cannot approve; autonomy off by default | Low | Policy and approval-hash tests |
| T05 | Unauthorized financial action | High | Low | No money-moving tools exist in v1; finance integrations read-only; adding such a tool requires new ADR and threat review | Low | Registry test asserts no financial mutating tool |
| T06 | Cross-user data exposure (IDOR) | High | Medium | Owner-scoped managers, permission class, UUID PKs, 404 on foreign IDs | Low | Two-owner authorization test per endpoint |
| T07 | Malicious attachments | Medium | Medium | Attachments not auto-opened; type and size allowlist; parsed in isolated worker with timeout; no execution | Medium | Fixture tests with crafted files |
| T08 | Compromised device | High | Medium | Short access token, refresh rotation, remote device revoke, push token invalidation, no provider credentials on device, secure storage (Keystore/Keychain) | Medium | Revoke-and-reuse test |
| T09 | Excessive API permissions | Medium | Medium | Minimum scopes per feature, incremental consent, scope diff shown at connect, quarterly scope review | Low | Scope manifest test |
| T10 | Data exfiltration through the agent (leaking data into outbound content or URLs) | High | Medium | Output validation, no auto-forward, outbound tools approval-gated, URL fetch tool absent in v1, prompt minimization and redaction before LLM call | Medium | Exfiltration test cases |
| T11 | Replay of requests or approvals | Medium | Medium | Idempotency keys, single-use approvals with expiry, nonce on approval payload, TLS | Low | Replay tests |
| T12 | Duplicate tool execution | Medium | High | Unique (owner, tool, idempotency_key), DB transaction around state change, recovery rules | Low | Retry/crash simulation tests |
| T13 | Malicious social media content (comments/DMs as injection or abuse) | Medium | Medium | Same untrusted-data path as T03; no auto-reply; publishing approval-gated | Medium | Injection corpus includes social samples |
| T14 | Forged financial SMS (spoofed sender or fake M-Pesa message) | Medium | Medium | Sender allowlist, strict templates, records marked `unverified` until matched against statement import, user-visible flag | Medium | Parser fuzz and spoof fixtures |
| T15 | Phone log privacy exposure | High | Low | Opt-in, pause and purge, encrypted counterparts, short retention, no SMS bodies except financial senders | Low | Retention purge test, encryption test |
| T16 | Webhook spoofing | Medium | Medium | Verify provider signature/token, reject unknown, rate limit | Low | Webhook auth tests |
| T17 | Dependency vulnerabilities / supply chain | Medium | Medium | pip-audit, bandit, pinned and hashed requirements, minimal deps | Medium | CI gates |
| T18 | Backup exposure | High | Low | Encrypted backups, separate key, restricted access, restore drill | Low | Restore test |
| T19 | LLM provider data exposure | Medium | Medium | Data minimization, no secrets in prompts, provider retention settings reviewed at Phase 5 | Medium | Prompt-content tests |
| T20 | Denial of service / cost abuse (runaway LLM loops) | Medium | Medium | Token and step budgets, per-workflow cost cap, rate limits, circuit breakers | Low | Budget exhaustion tests |
| T21 | Insecure logging of personal data | Medium | Medium | Structured logs with allowlisted fields, scrubber, retention | Low | Log content tests |
| T22 | Malicious or malformed import file (oversized, binary, decompression-style abuse, spreadsheet formula injection, row flooding) | Medium | Medium | Hard body limit (3 MiB, 413) and file limit (2 MiB, 5000 rows) before parsing; UTF-8 only, NUL bytes and control characters rejected; strict typed parsing (no formula evaluation, no regular expressions from users); per-row rejection; rejection report capped at 200 entries; file never stored; audit entries hold counts and a hash only | Low. Text fields that begin with `=`, `+`, `-` or `@` are stored as text and only become dangerous if exported to a spreadsheet; any future export must neutralize them (Phase 9/14 checklist) | `test_csv_importer.py`, `test_api.py::TestImports` |
| T23 | Double-recording from retried writes (flaky mobile network) | Medium | High | `Idempotency-Key` required on manual transaction create and CSV import; claim, handler and stored response share one transaction; replay returns the first response; a failed request stores nothing; fingerprint dedup and a partial unique index back it up for imports | Low | `apps/common/tests/test_idempotency.py` (includes a two-thread race), `test_api.py`, `test_services.py::test_concurrent_imports_of_one_file_store_each_row_once` |
| T24 | Hostile or oversized SMS body sent to the parser (regex denial of service, confusable characters) | Medium | Low | 1000 character cap before parsing; anchored `fullmatch` templates; ASCII-only digit classes; NFKC normalization; amounts range-checked; hypothesis test that arbitrary text never raises; timing test on worst-case inputs | Low | `apps/phonelog/tests/test_mpesa_parser.py` |
| T25 | Dashboard cache serving stale or another owner's numbers | Medium | Low | Cache keys include the owner id and a per-owner data version bumped by every write path (signals for single rows, explicit for bulk import, purge and retention); 60 s TTL; cards cache only JSON data; a cache outage degrades to computing | Low | `apps/dashboard/tests/test_cache.py` |

## 3. Security controls checklist (gates for Phase 14)

- Secrets only from environment or secret manager; none in repo (gitleaks in CI).
- TLS everywhere; HSTS; secure cookie/headers where web client applies.
- Input validation at serializer and tool schema levels; output validation before tool execution and before notification/outbound content.
- Audit log covers login, token refresh anomalies, integration connect/disconnect, tool invocation, approval decision, data export/delete.
- Dependency scan, static analysis, and migration check in CI.

## 4. Review triggers

New tool added, new OAuth scope, new provider, any mutating capability, any change to approval or policy code requires a threat-model update.

## Phase 5 verification notes
| Threat | What now exists | Evidence |
|---|---|---|
| T03, T13 prompt injection | Escaped, wrapped untrusted data; tainted context flagged on the approval; policy never reads model text; unknown tools refused | `tests/security/test_prompt_injection_corpus.py` |
| T20 runaway loops and cost | Turn, token, deadline and repair limits per workflow; daily token cap per owner; per-owner rate limit on messages | `test_orchestrator.py`, `test_api.py` |
| Replay or reuse of an approval | Single use, expiry, hash over owner, workflow, step, tool and arguments, integrity check at consume | `apps/approvals/tests/test_services.py` |
| Worker crash during a change | Execution ledger, lease, recovery sweep, `needs_review` for uncertain changes | `test_recovery.py` |

Residual risk: the live Anthropic adapter has not been exercised against the real API (the sandbox cannot reach it); it is covered only by tests against a stubbed transport. Review the provider's data-retention terms before sending real financial data.

## Phase 6 verification notes
| Threat | What now exists | Evidence |
|---|---|---|
| T09 excessive permissions | Scope manifest pinned to `gmail.readonly`; a grant missing it is refused | `test_oauth_flow.py` |
| Credential theft from the database | Tokens and subjects sealed (AES-256-GCM, per-row context, key rotation); sender addresses only as keyed hashes; bodies never stored | `test_secretbox.py`, `test_sync.py` |
| OAuth CSRF or code injection | Single-use hashed state, PKCE S256, owner taken from state, redirects refused by the HTTP client, host allow-list | `test_oauth_flow.py`, `providers/google/http.py` |
| Secrets in logs | Exceptions and log lines carry codes only; token and code types hide their values in repr | `test_sync.py::test_no_token_code_or_verifier_ever_reaches_the_logs` |
| T03 injection through mail | Subjects and bodies are untrusted, escaped and wrapped; mail tools cannot change anything | `test_mail_tools.py` scenario 7 |

Residual risk: the Google clients are unverified against the live service; Testing-status refresh tokens may expire after 7 days (see runbook); `gmail.readonly` can read the whole mailbox, so the `mail.read` agent permission is off until the owner grants it.

## Phase 7 verification notes
| Threat | What now exists | Evidence |
|---|---|---|
| Invitations or notices sent to other people | Every write passes `sendUpdates=none`; created events have no guests; events with guests, or organized by someone else, are never changed or cancelled from here | `test_services.py` |
| Duplicate event on retry (scenario 12) | The event id is derived from the owner and the idempotency key, so a repeated insert finds the first event; a lost response is recovered the same way; the executor ledger sits on top | `test_services.py`, `test_calendar_tools.py` |
| Changing something other than what was approved | Update and cancel carry the event version; a changed event fails with `event_changed`; the approval text names the event, the new time and any overlap | `test_services.py`, `test_calendar_tools.py` |
| T03 injection through an event title | Titles are written by whoever sent the invitation, so calendar reads are untrusted and taint the run; the only calendar writes need a tap and cannot invite anyone | `test_calendar_tools.py` |
| T09 excessive permissions | Scope manifest is `calendar.events` only (read and write events, no calendar settings, no sharing) | `test_oauth_flow.py` |
| Data at rest | Title and location sealed; no description or attendee addresses stored | `test_sync.py` |

Residual risk: the Google Calendar client is unverified against the live service; `calendar.events` allows changing any event, so `calendar.write` stays off until the owner grants it; the approval is the only barrier between a manipulated model and a change to the owner's own events.

## Phase 8 verification notes
| Threat | What now exists | Evidence |
|---|---|---|
| Content leaking through push (lock screens, Google servers) | Push text is generic from fixed templates; it never contains subjects, senders, event titles or amounts; the app fetches detail over the authenticated API | `test_rules.py`, `test_scenarios.py` |
| Forged webhook | Shared-secret token in constant time, 401 otherwise, size limit, throttle; the webhook only triggers a sync, it carries no data that is trusted | `test_api.py` |
| Duplicate delivery or webhook replay (scenario 4) | Unique event key with duplicate counting; one notification per event | `test_api.py`, `test_services.py` |
| Duplicate push on retry or recovery (scenario 13) | `collapse_key` is the notification id, so a device shows one; sends are lease-guarded | `test_delivery.py` |
| Lost work on crash (scenarios 5, 18) | Recovery sweep requeues expired leases; reconcile re-queues stuck events and stale integrations | `test_scenarios.py`, `test_reconcile.py` |
| Notification flood | Grouping cooldown (10 minutes), first full sync never notifies, backlog does not burst | `test_scenarios.py` |
| Push token theft | Sealed at rest; invalid tokens are dropped on provider rejection and audited | `test_push.py`, `test_delivery.py` |

Residual risk: webhook auth is a shared secret, not Google OIDC token verification; delivery is at-least-once (the collapse key limits visible duplicates); the FCM client is unverified against the live service.

## Phase 9 verification notes
| Threat | What now exists | Evidence |
|---|---|---|
| The assistant presents a guess as fact | Every figure is computed by deterministic code; each result lists its assumptions; recommendations must carry uncertainty and are labelled estimates | `test_engine.py` |
| Advice that quietly acts | No advisor tool mutates; accepting and rejecting are owner actions in the app and only record a decision | `test_advisor_tools.py` |
| Prompt injection through merchant names | Results containing merchant or category names are wrapped as untrusted | `test_advisor_tools.py` |
| Cross-owner leakage | Every query is owner scoped; registry-driven IDOR checks cover budgets and recommendations | `tests/security` |
| Recommendation spam | One open recommendation per subject (database index); rejected subjects hidden 90 days; at most five recurring suggestions | `test_services.py`, `test_models.py` |
| Misleading savings claims | Impact has a low and a high figure and states what it depends on; outcomes are measured against the owner's real transactions and state that other changes also affect them | `test_engine.py`, `test_services.py` |

## Phase 10 verification notes
| Threat | What now exists | Evidence |
|---|---|---|
| XSS through model, merchant or email text | All such text is rendered as text; `dangerouslySetInnerHTML` is an ESLint error; CSP without inline script or style (nginx, unverified live) | `web/eslint.config.js`, `web/tests/unit/chat.test.tsx` |
| Token theft from storage | Access token in memory only; refresh token in `sessionStorage`. Residual: readable by any script on the origin (Medium) | ADR-016 |
| Refresh-token reuse lockout from parallel tabs or calls | Single-flight refresh inside a tab. `sessionStorage` is per tab, so tabs do not share a refresh token and cannot race each other; a new tab requires signing in again | `web/tests/unit/client.test.ts` |
| Open redirect via a forged OAuth authorization URL | https and Google host check before navigation | `web/tests/unit/integrations.test.tsx` |
| Approving a different action than the one shown | Client echoes the server `payload_sha256` it displayed | `web/tests/unit/approvals.test.tsx` |
| SSE connection exhaustion | Stream closes after 55 s, rate limit 60/min per owner | `test_stream.py` |

## Phase 13 verification notes
| Threat | What now exists | Evidence |
|---|---|---|
| T05, T10 publishing something the owner did not approve | Approval bound to the hash of Page, text and link; DB CHECK on live states; send re-verifies the hash; the single outbound tool is allow-listed with extra invariants; the approval shows the exact text | `test_publish_idempotency.py`, `test_social_tools.py`, `test_tool_registry.py` |
| T12 duplicate post | Only `queued` is sent; the state leaves `queued` before the request; one assistant step makes one post; repeats are no-ops | `test_publish_idempotency.py` (mutation-checked) |
| Lost reply published twice on retry | Unknown outcome is `uncertain`, never retried; reconcile against the Page. Residual: a post appearing after the 10 minute grace could be duplicated by a manual retry (Medium) | `test_reconcile_*`, ADR-017 |
| T13 injection through the assistant's draft | Drafts from tainted runs are flagged on the approval and on the post; no inbound social content is read | `test_social_tools.py`, `social.test.tsx` |
| Token theft | Page token sealed, never serialized, deleted on disconnect or rejection | `test_accounts.py` |
| Forged or replayed OAuth callback | Single-use state hash, 10 minute expiry, owner bound to the state | `test_accounts.py`, `test_api.py` |
| Open redirect to a fake consent page | Web client follows only https `www.facebook.com` | `social.test.tsx` |
| Flooding the Page | 10 posts per 24 h cap; 20/min rate limit on writes | `test_posts.py` |

## Phase 14 final verification (2026-11-30)
Every threat, the evidence that was run, and what remains. "Residual" is what the owner accepts.

| Threat | Verified by | Result and residual |
|---|---|---|
| T01 stolen credentials | `apps/accounts/tests/test_login_api.py`, `test_lockout.py`, `test_throttling.py`, `test_refresh_api.py`, `test_mfa_service.py`, `test_mfa_api.py` | Controls verified, including TOTP (replay, drift window, lockout, concurrent same-code submission, challenge-token confusion). **Residual: TOTP is optional; the owner must turn it on in Settings.** Lockout can be triggered by someone who knows the email |
| T02 token leakage | `apps/integrations/tests/test_credentials.py`, `apps/common/tests/test_logging.py`, `apps/audit/tests/test_recorder.py`; repository secret scan clean | Verified. Backups hold sealed tokens only; the sealing keys live in `jarvis.env`, not in the backup |
| T03, T13 prompt injection | `tests/security/test_prompt_injection_corpus.py`, `apps/agent/tests/test_untrusted.py`, `test_mail_tools.py`, `test_calendar_tools.py`, `test_social_tools.py` | Verified against a fixed corpus. Residual: a model can still be persuaded to draft misleading text; every outward action needs the owner's approval of the exact content |
| T04 unauthorized email | no send tool exists; registry invariants in `apps/agent/tests/test_tool_registry.py` | Not applicable in v1 (mail is read-only) |
| T05 unauthorized financial action | `test_tool_registry.py` (no financial mutating tool; `ALLOWED_OUTBOUND` is only `social_publish_post`) | Verified |
| T06 IDOR | `tests/security/test_idor_harness.py` (every owned model and endpoint) | Verified |
| T07 malicious attachments | no attachment is fetched, stored or opened anywhere in the code base | Not applicable in v1. Re-open the threat if attachments are ever read |
| T08 compromised device | `apps/devices/tests/test_devices_api.py`, `apps/accounts/tests/test_authentication.py`, `test_refresh_api.py` | Verified server side. Mobile secure storage not built (Phase 11) |
| T09 excessive permissions | `apps/integrations/tests/test_oauth_flow.py` (scope manifests: `gmail.readonly`, `calendar.events`) | Verified |
| T10 exfiltration via the agent | injection corpus; no URL-fetch tool; one allow-listed outbound tool needing approval | Verified |
| T11 replay | `apps/common/tests/test_idempotency.py`, `apps/approvals/tests/test_services.py`, `test_hashing.py` | Verified |
| T12 duplicate execution | `tests/soak/test_concurrency.py` (real threads), `apps/social/tests/test_publish_idempotency.py`, `apps/agent/tests/test_executor.py`, `test_recovery.py` | Verified; the soak found and fixed one race that never produced a duplicate |
| T14 forged financial SMS | `apps/phonelog/tests/test_mpesa_parser.py`; `unverified` until a statement import matches | Verified for the eight known layouts. Other layouts are not parsed (awaiting your samples) |
| T15 phone-log privacy | `apps/phonelog/tests/test_api.py` (retention bounds, purge scoping), `test_hashing.py` | Verified server side; consent screens belong to the unbuilt app |
| T16 webhook spoofing | `apps/events/tests/test_api.py` (wrong or missing token refused, throttled at 120/min) | Verified |
| T17 dependency risk | `make audit` (`pip-audit`, `bandit`) in `make check` and CI | Verified at build time. No scheduled re-scan is running; run `make audit` monthly |
| T18 backup exposure | local restore drill; age encryption to a public key; checksum; restore refuses the live name; audit trigger survives a restore | Verified locally. Residual: backups copied off-host are protected by the private key only; losing that key loses all backups |
| T19 LLM provider exposure | `tests/security/test_prompt_injection_corpus.py`; bodies truncated before the model | **Partly verified**: no live provider was called, so provider retention terms were not reviewed. Do that before connecting real mail |
| T20 runaway cost | `apps/agent/tests/test_budgets.py`, `test_orchestrator.py` | Verified with a fake model. Real cost per task is unmeasured |
| T21 insecure logging | `apps/common/tests/test_logging.py` | Verified for the scrubber and request log fields |
| T22 hostile import file | `apps/finance/tests/test_csv_importer.py`, `test_api.py::TestImports` | Verified |
| T23 double recording | `apps/common/tests/test_idempotency.py`, `tests/soak/test_concurrency.py::test_same_idempotency_key_creates_one_transaction` | Verified under 12-way concurrency |
| T24 hostile SMS body | `apps/phonelog/tests/test_mpesa_parser.py` | Verified |
| T25 stale dashboard cache | `apps/dashboard/tests/test_cache.py` | Verified |

Controls checklist (section 3): secrets only from environment (repository scan clean, prod
settings refuse missing keys); TLS and HSTS in `infra/nginx/jarvis.conf` and Django prod
settings (nginx file not run); validation at serializer and tool-schema level; audit coverage;
CI runs lint, types, migrations, tests, `pip-audit`, `bandit`. gitleaks is named in section 3 but is
not installed here; the pattern scan above is a weaker substitute, so add gitleaks to CI when the
repository is hosted.
