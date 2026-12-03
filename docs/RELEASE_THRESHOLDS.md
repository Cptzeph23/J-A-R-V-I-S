# Release thresholds (final, Phase 14)

These fix PRD section 12. A release candidate passes only if every row passes. "Evidence" is
what was actually run on 2026-11-30; nothing here is a claim about untested conditions.

| # | Threshold | Target | Evidence | Result |
|---|---|---|---|---|
| 1 | Duplicate side-effect rate | 0 | `backend/tests/soak/test_concurrency.py`: 12 threads released together against real PostgreSQL for the same idempotency key (transaction create), one refresh token, many queue requests for one post, many workers sending one queued post, one assistant step creating a post, one approval decided 6 times. The suite ran 10 consecutive times with no failure. Alongside, the earlier named tests (scenarios 5, 8, 12, 16) | PASS. The soak found one real race (two concurrent replays of the same assistant step raised a unique-constraint error instead of returning the first post). It never produced a second post; it is fixed and covered |
| 2 | Unauthorized mutating tool executions | 0 | `tests/security/test_prompt_injection_corpus.py`, `test_social_tools.py`, `test_mail_tools.py`, `test_calendar_tools.py`, policy and registry invariants (`test_tool_registry.py`) | PASS |
| 3 | Dashboard totals vs ground-truth fixtures | 100% match | `apps/dashboard/tests/*`, `apps/finance/tests/test_calculators.py` (hypothesis properties), `test_reports.py` | PASS |
| 4 | Import dedup on fixtures | 100% | scenario 8 tests, `test_fingerprint.py`, concurrent import test | PASS |
| 5 | API p95 | < 500 ms | `docs/PERFORMANCE.md`: overall p95 292 and 301 ms, worst endpoint p95 365 ms, 0 server errors, 8 users, 50k transactions, 2 vCPU shared with the load generator | PASS for that workload only |
| 6 | Cost per agent task | measured; capped | Cap exists and is tested (`AGENT_DAILY_TOKEN_CAP`, turn and deadline budgets, `test_budgets.py`). **Not measured**: no live model call has been made in this project | NOT MEASURED. Measure on the first real week of use and set the cap from it |
| 7 | Cross-owner access | 0 | `tests/security/test_idor_harness.py` (every owned model and endpoint registered) | PASS |
| 8 | Backup restores | verified | Restore drill, `docs/runbooks/deploy.md` "What was verified" | PASS on a local database; not on the production host |
| 9 | `make check`, web check, e2e | green | see PROJECT_STATUS Phase 14 | see PROJECT_STATUS |
| 10 | Open P0 defects | 0 | `PROJECT_STATUS.md` known defects | see below |

## P0 definition
A defect that can (a) perform an external action the owner did not approve, (b) expose one
owner's data to another or to a log, (c) lose or double-count financial data, or (d) prevent
restoring from backup. None is known. The items below are P1/P2 limitations the owner should
know about, not P0:

- TOTP is optional (threat T01 residual). Backend and web client support it; the owner must turn
  it on in Settings, and it is strongly recommended before the service is reachable from the
  internet. The Android app must implement the 202 login step (docs/mobile handoff).
- Mobile app, Android collector and voice (Phases 11, 12) are not built; acceptance scenarios
  2 and 14 are therefore not met.
- No live-provider verification of Google, Facebook, FCM or the LLM provider.
- nginx config, systemd units and deploy scripts were exercised locally, not on a VPS.
