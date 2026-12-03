# ADR-019: TOTP second factor for the owner login

Status: Accepted (owner chose "MFA (TOTP)" on 2026-12-02). Closes the main residual of threat T01.

## Decision
- Optional per account, off until the owner enrols. Enrolment: `POST /auth/mfa/enroll` returns the base32 secret and an `otpauth://` URI once; it protects nothing until `POST /auth/mfa/confirm` accepts a first valid code and returns 10 recovery codes (shown once).
- TOTP per RFC 6238 using only the standard library: HMAC-SHA1, 6 digits, 30 s step, accepting the previous, current and next step (clock drift). Verified against the RFC test vectors. SHA-1 is what authenticator apps universally support; HMAC-SHA1 is not weakened by SHA-1 collisions.
- Replay protection: `last_used_step` is advanced under `SELECT ... FOR UPDATE`; a code at or before that step is refused, so two simultaneous submissions of one code produce exactly one session.
- Login becomes two steps only for accounts with the factor on: password success returns HTTP 202 `{mfa_required, mfa_token, mfa_expires_at}` and creates no device or session. `POST /auth/mfa/verify` finishes it. Existing clients that check for 200 keep working for accounts without the factor.
- The challenge is a short-lived JWT (5 minutes) with `typ="mfa"` and no `did` claim, so it cannot authenticate any API call. It carries the device details the client sent at the password step.
- Failures: wrong codes feed a per-account lockout under a key separate from the password lockout (5 failures, 15 minutes) and the `mfa` IP throttle (10/min). Failures and successes are audited without the submitted code.
- Secret storage: sealed with AES-GCM, context `mfa-secret:{owner_id}`, so a sealed value cannot be moved to another owner. Recovery codes are stored as SHA-256 digests (they are 50 bits of random input, never user-chosen) and used once with an atomic `UPDATE ... WHERE used_at IS NULL`.
- Turning it off or replacing recovery codes needs a current code; turning it off also needs the password. A stolen session alone cannot remove the factor.
- Break-glass: `manage.py reset_mfa --email ... --yes` (shell access is the proof of ownership). It removes the factor, signs out every device and audits `auth.mfa_reset`.

## Why not
- SMS codes: SIM swap is the realistic attack on a phone-centred assistant.
- WebAuthn/passkeys: stronger, but the Android app and web client both need new flows and a verified relying-party setup; a candidate for later.
- Mandatory TOTP: would lock the owner out of a fresh install before they can enrol; the owner decides when to turn it on.

## Consequences
- Someone who knows the password can keep the code step locked for 15 minutes (availability traded for security, as with the password lockout).
- The Android app must handle the 202 step (docs/mobile/PHASE11_FLUTTER_HANDOFF.md).
- The authenticator secret is displayed as text and an `otpauth://` link; there is no QR image, to avoid adding a rendering dependency. Entering the key by hand works in every authenticator app.
- Not verified against a real authenticator app (none available here); the algorithm is verified against RFC 6238 vectors.
