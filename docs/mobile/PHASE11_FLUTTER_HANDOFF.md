# Phase 11 handoff: Flutter app and Android collector

Status: specification for you to build on your own machine. The workspace could not reach
pub.dev, the Flutter SDK or the Android SDK (checked 2026-12-01), so none of this has been
compiled. Everything about the server below was checked against the running backend with
`scripts/mobile_reference_client.py` (all behaviours held).

Sources of truth: `docs/api/openapi.yaml` (regenerate with `make schema`), `docs/06-api-contracts.md`,
ADR-003, ADR-007, ADR-010, `docs/09-mpesa-sms-templates.md`, threats T08 and T15 in `docs/07`.

## 1. Setup rules
- Record Flutter, Dart and every package version in `docs/VERSIONS.md` after checking pub.dev on the day; pin exact versions; commit `pubspec.lock`. No version here is a recommendation.
- Package responsibilities (choose what you prefer, keep the list short): HTTP with streaming support, secure storage (Android Keystore backed), local SQLite for the outbox, FCM, WorkManager, state management, a JSON codec. Keep the Kotlin collector free of third-party libraries.
- Generate the API client from `openapi.yaml` or hand-write a thin one; either way the error envelope `{error:{code,message,details,request_id}}` is parsed in one place and `request_id` is shown on error screens.
- Dev server: `make` targets in the repo root start the backend; the emulator reaches the host at `http://10.0.2.2:8000`. Release builds talk to HTTPS only; cleartext is allowed in debug builds only.

## 2. Authentication (must match the server exactly)
| Rule | Detail |
|---|---|
| Login | `POST /auth/login {email, password, device:{platform:"android", name, app_version}}` returns access token (10 min), refresh token (30 days) and the device record. Registering the device is part of login. **If the owner turned on two-factor, login answers HTTP 202 `{mfa_required, mfa_token, mfa_expires_at}` instead of tokens; show a code field (authenticator or recovery code) and `POST /auth/mfa/verify {mfa_token, code}`, which returns the normal token body. The challenge lasts 5 minutes, the code works once, and 5 consecutive wrong codes give 429 with `Retry-After`. Treat any status other than 200 or 202 from login as failure. Never send the challenge token as a bearer token: it is rejected.** `scripts/mobile_reference_client.py` shows the flow (set `APP_TOTP_SECRET`) |
| Storage | Refresh token in Keystore-backed secure storage. Access token in memory only. Never log either. Exclude app data from Android backup (`allowBackup=false`, `dataExtractionRules`) |
| Refresh | Single-flight: all concurrent 401s wait on one `POST /auth/refresh`. The server rotates the token on every call |
| Lost response | If the app dies or the network drops after sending a refresh but before storing the reply, the old token is now spent. Replaying it returns 401 (inside 10 s it only fails; after that it **revokes the device**). So: on a 401 from refresh, go to the login screen; never retry a refresh with a token you have already sent unless you know it was not received (connection failed before sending) |
| Logout | `POST /auth/logout`, then wipe secure storage and the outbox keys |
| Revoked device | Any 401 that refresh cannot fix means sign in again. Show "this device was removed" if the code says so |
| App lock | Require device biometrics or PIN to open the app (local gate; not a server feature) |

## 3. Idempotency and the outbox
- Every POST that creates or changes something carries `Idempotency-Key`. Generate the key **once per logical operation and persist it in the outbox before the first send**; reuse it on every retry. A new key for the same operation is a duplicate risk.
- Same key with the same body returns the original result. Same key with a different body is `409 idempotency_conflict`: never edit a queued request; cancel and create a new one.
- Outbox rows: id, method, path, body, idempotency key, state (pending, sending, done, dead), attempts, next_attempt_at. A crash while `sending` returns the row to `pending`: retrying with the same key is safe by design (scenario 2).
- Backoff with jitter (suggest 2 s doubling to 15 min). Honour `Retry-After` on 429. 5xx and network errors retry; other 4xx do not (mark dead and surface). `413`: halve the batch.
- Do not queue approvals or agent messages for later sending without telling the user: an approval decision is time-limited (it expires) and must show that it was not yet delivered.

## 4. Screens
Sign in; Dashboard (summary, spending, calls, messages, email, activity: render `available:false` with its reason, never a zero); Chat (conversations, messages, live run, inline approval); Approvals; Notifications (list, ack); Integrations (open the Google consent URL only if it is `https://accounts.google.com`, as the web client does); Social (Facebook Page: connect link only `https://www.facebook.com`, drafts, approve with the shown hash); Settings (permissions, devices with revoke, notification preferences, phone collection). Behaviour reference: the web client in `web/src/features/*` and its tests in `web/tests/unit`.

## 5. Chat and live updates
- `POST /agent/conversations/{id}/messages {content, source:"text"}` (with `Idempotency-Key`) returns 202 `{message, workflow}`; `409 workflow_active` while a run is open; `429 daily_budget_exceeded`.
- Follow the run with `GET /agent/workflows/{id}/stream` (SSE, send the Bearer header, so use an HTTP client that streams; the browser `EventSource` does not apply). Events: `snapshot` (full state, repeated on change), `done {state}`, `timeout`, `gone`; comment lines are heartbeats every 15 s; the server closes after about 55 s and suggests `retry: 3000`. Reconnect until `done`. Fall back to polling `GET /agent/workflows/{id}` every 2 s if the stream cannot connect.
- Approval card: show `destination_summary`, the exact `action_payload`, a warning when `tainted` is true, and the expiry. Decide with `POST /agent/approvals/{id}/decision {decision, payload_sha256, confirmation:"tap"}`: echo the hash you displayed. The server refuses if the content changed.

## 6. Push (ADR-007)
After login and on every FCM token change: `POST /devices/{id}/push-token {provider:"fcm", token}`. On logout `DELETE` it. A push carries `title`, `body`, the notification's `data` and `notification_id` (the text is built by the server and is visible on the lock screen: keep titles generic, which is the server's job, and let the app hide content on the lock screen by notification channel settings). Fetch full details with the API after unlock; tapping opens the item. Mark read with `POST /notifications/{id}/ack`. Server delivery uses FCM HTTP v1 and has never reached a real device: the first real push is its live test.

## 7. Android collector (ADR-010, threats T08, T15)
Server contract (already built, `docs/06` section 4 "Phase 4"):
| Endpoint | Per record |
|---|---|
| `POST /phone/calls/batch` | `source_record_id` (stable id from the call log), `direction` incoming, outgoing, missed, rejected, `started_at` with UTC offset, `duration_seconds` (**must be 0 for missed and rejected**), optional counterpart |
| `POST /phone/messages/batch` | `source_record_id`, direction, `occurred_at`, `length_chars`, optional counterpart. **No text** |
| `POST /phone/sms/financial/batch` | `source_record_id`, `sender` (only `MPESA` is parsed), `received_at`, `body`. Only SMS from allowlisted senders may be read and sent; the server parses and discards the body |
| `GET, PUT /phone/collection-settings` | `enabled` (default false), `paused`, `retention_days` 1 to 365 |
| `DELETE /phone/records` | `all=true` or `before=`, optional `kinds` |

Batches hold at most 500 records. The response lists rejected records by index; a rejected record is final, do not resend it. Uploads while disabled or paused return `409 collection_disabled` or `collection_paused`: stop uploading and show the state; do not queue.

Client rules:
1. Off by default. A consent screen states exactly what is read (calls: type, time, duration; messages: direction, time, length; SMS: only from financial senders, text sent once and not kept) and that phone numbers are hashed on the server. Request `READ_CALL_LOG` and `READ_SMS` only when the owner turns the matching option on, and handle denial and later revocation by switching the option off.
2. Pause and purge are one tap and always visible while collection is on; purge calls the endpoint and also clears the local outbox of phone records.
3. Never read SMS from non-financial senders; filter in Kotlin before anything leaves the native layer. Never log numbers or bodies. Never send message text.
4. Incremental sync: remember the highest uploaded call-log id and SMS id per kind; scan from there; dedup is server-side by `source_record_id`, so a re-scan after a crash is harmless.
5. Schedule with WorkManager (periodic, network required, battery not low) plus a content observer while the app is in the foreground. No foreground service, no wake locks, no always-on listener.
6. Distribution is sideloaded (ADR-010): Google Play restricts these permissions. If you plan Play distribution, stop and revisit the ADR first.
7. M-PESA layouts beyond the eight supported ones arrive as `unparsed`; that is expected until samples are added to `docs/09`.

## 8. Tests to write and the evidence to return
| Area | Test |
|---|---|
| Contract | A Dart integration test that repeats `scripts/mobile_reference_client.py` step for step against a local backend |
| Refresh | Concurrent 401s cause exactly one refresh call; a 401 from refresh clears the session |
| Outbox | Kill the process between send and ack; restart; the same key is sent; the server shows one row (scenario 2). Airplane-mode toggle test |
| Collector | Fake content providers: incremental scan, filter drops non-financial SMS, `missed` sends duration 0, denied permission switches the option off |
| Privacy | Log capture test: no tokens, numbers or bodies in logs; screenshots and recents hidden on sensitive screens (`FLAG_SECURE`) |
| Scenario 14 | Start a run on the phone, open the web client: same conversation and run state (server side already works; verify on both) |
| Battery and network | 24 h idle with collection on, measured with `adb shell dumpsys batterystats` and `dumpsys netstats` after `--reset`; record device, OS, numbers in `docs/PERFORMANCE.md`. Budget: SRS NFR for mobile idle usage |

## 9. Definition of done and what to send back
`flutter analyze` clean, tests above pass on an emulator and one real device, the reference
script passes against the backend, battery and network numbers recorded, the versions file
updated, and a list of anything that deviated. Send the failing output of anything that does not
work; the server side can be changed here if the contract is the problem (for example a missing
field), as a backend change with tests.
