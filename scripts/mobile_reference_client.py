"""Reference behaviour for the mobile client, as a runnable script (stdlib only).

Exercises, against a running backend, the exact sequence the Android app must implement:
login as an Android device, enable collection, upload a call batch twice with the same
Idempotency-Key and with a fresh key (dedup), upload a financial SMS batch, read the dashboard,
pause (uploads must be refused with 409), refresh the token, purge, log out.

    API_BASE=http://127.0.0.1:8000 APP_EMAIL=... APP_PASSWORD=... \\
        python scripts/mobile_reference_client.py

If the account has two-factor on, also set APP_TOTP_SECRET (the base32 key shown at enrolment).
Login then follows the two-step flow: 202 with a challenge, then POST /auth/mfa/verify. A code
works once, so a second login within the same 30 second step waits for the next one (a code from
the step in which enrolment was confirmed is also spent: wait 30 seconds after enrolling).

Use a throwaway database: it writes and then purges phone records. Exit code 1 on any deviation.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta

BASE = os.environ.get("API_BASE", "http://127.0.0.1:8000").rstrip("/")
failures: list[str] = []


def call(
    method: str, path: str, body: object = None, token: str = "", key: str = ""
) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Accept": "application/json"}
    if data:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if key:
        headers["Idempotency-Key"] = key
    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        raw = error.read()
        return error.code, json.loads(raw) if raw else {}


_last_step = 0


def totp_code(secret_b32: str) -> str:
    """RFC 6238 (SHA-1, 6 digits, 30 s). Waits for a new step if this one was already used."""
    global _last_step
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    step = int(time.time()) // 30
    while step <= _last_step:
        time.sleep(1)
        step = int(time.time()) // 30
    _last_step = step
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**6).zfill(6)


def login(email: str, password: str) -> tuple[int, dict]:
    """Password step, then the code step when the server answers 202."""
    status, body = call(
        "POST",
        "/api/v1/auth/login",
        {
            "email": email,
            "password": password,
            "device": {"platform": "android", "name": "reference-client", "app_version": "0.0.0"},
        },
    )
    if status != 202:
        return status, body
    secret = os.environ.get("APP_TOTP_SECRET", "")
    if not secret or not body.get("mfa_token"):
        return status, body
    return call(
        "POST",
        "/api/v1/auth/mfa/verify",
        {"mfa_token": body["mfa_token"], "code": totp_code(secret)},
    )


def expect(label: str, condition: bool, detail: object = "") -> None:
    print(("ok   " if condition else "FAIL ") + label + ("" if condition else f"  -> {detail}"))
    if not condition:
        failures.append(label)


def main() -> int:
    email, password = os.environ.get("APP_EMAIL", ""), os.environ.get("APP_PASSWORD", "")
    if not email or not password:
        print("Set APP_EMAIL and APP_PASSWORD.", file=sys.stderr)
        return 2

    status, session = login(email, password)
    expect("login as an android device", status == 200 and "refresh_token" in session, status)
    if status != 200:
        return 1
    token, refresh = session["access_token"], session["refresh_token"]

    status, settings = call(
        "PUT",
        "/api/v1/phone/collection-settings",
        {"enabled": True, "paused": False, "retention_days": 90},
        token,
    )
    expect("enable collection (explicit opt-in)", status == 200 and settings["enabled"], status)

    now = datetime.now(UTC).replace(microsecond=0)
    run = uuid.uuid4().hex[:8]
    records = [
        {
            "source_record_id": f"ref-{run}-{i}",
            "direction": d,
            "started_at": (now - timedelta(minutes=10 * i)).isoformat(),
            "duration_seconds": 0 if d in ("missed", "rejected") else 30 * i,
        }
        for i, d in enumerate(["incoming", "missed", "outgoing", "rejected"], start=1)
    ]
    key = str(uuid.uuid4())
    status, first = call("POST", "/api/v1/phone/calls/batch", {"records": records}, token, key)
    expect("batch accepted", status == 200 and first.get("created") == 4, (status, first))
    status, replay = call("POST", "/api/v1/phone/calls/batch", {"records": records}, token, key)
    expect(
        "retry with the same Idempotency-Key returns the same result",
        status == 200 and replay == first,
        (status, replay),
    )
    status, again = call(
        "POST", "/api/v1/phone/calls/batch", {"records": records}, token, str(uuid.uuid4())
    )
    expect(
        "same records under a new key are duplicates, not new rows",
        status == 200 and again.get("created") == 0 and again.get("duplicates") == 4,
        (status, again),
    )
    status, mixed = call(
        "POST",
        "/api/v1/phone/calls/batch",
        {
            "records": [
                records[0],
                {
                    "source_record_id": f"ref-{run}-bad",
                    "direction": "sideways",
                    "started_at": now.isoformat(),
                    "duration_seconds": 1,
                },
            ]
        },
        token,
        str(uuid.uuid4()),
    )
    expect(
        "a bad record is rejected by index without blocking the rest",
        status == 200 and len(mixed.get("rejected", [])) == 1,
        (status, mixed),
    )
    status, conflict = call(
        "POST", "/api/v1/phone/calls/batch", {"records": records[:1]}, token, key
    )
    expect(
        "same key with a different body is idempotency_conflict",
        status == 409 and conflict.get("error", {}).get("code") == "idempotency_conflict",
        (status, conflict),
    )

    status, sms = call(
        "POST",
        "/api/v1/phone/sms/financial/batch",
        {
            "records": [
                {
                    "source_record_id": f"ref-sms-{run}",
                    "sender": "MPESA",
                    "received_at": now.isoformat(),
                    "body": "not a recognised layout",
                }
            ]
        },
        token,
        str(uuid.uuid4()),
    )
    expect(
        "financial SMS batch accepted; unknown layout is counted unparsed, never guessed",
        status == 200 and sms.get("unparsed") == 1 and sms.get("transactions_created") == 0,
        (status, sms),
    )

    status, calls = call("GET", "/api/v1/dashboard/calls?range=today", None, token)
    expect("dashboard calls reads back", status == 200, status)

    status, _ = call("PUT", "/api/v1/phone/collection-settings", {"paused": True}, token)
    status, paused = call(
        "POST", "/api/v1/phone/calls/batch", {"records": records[:1]}, token, str(uuid.uuid4())
    )
    expect(
        "uploads while paused are refused with 409 collection_paused",
        status == 409 and paused.get("error", {}).get("code") == "collection_paused",
        (status, paused),
    )
    call("PUT", "/api/v1/phone/collection-settings", {"paused": False}, token)

    status, rotated = call("POST", "/api/v1/auth/refresh", {"refresh_token": refresh})
    expect(
        "refresh rotates the refresh token",
        status == 200 and rotated["refresh_token"] != refresh,
        status,
    )
    status, reuse = call("POST", "/api/v1/auth/refresh", {"refresh_token": refresh})
    expect("replaying the old refresh token is refused (401)", status == 401, (status, reuse))
    status, next_pair = call(
        "POST", "/api/v1/auth/refresh", {"refresh_token": rotated["refresh_token"]}
    )
    expect(
        "a replay inside the leeway window does not end the session",
        status == 200,
        (status, next_pair),
    )
    # Beyond the leeway (REFRESH_REUSE_LEEWAY_SECONDS) a replay revokes the device; that case is
    # covered by backend tests (test_refresh_api.py) and cannot be forced from outside.

    status, session = login(email, password)
    token = session["access_token"]
    status, purged = call("DELETE", "/api/v1/phone/records?all=true", None, token)
    expect("purge on request", status == 200, (status, purged))
    status, _ = call("POST", "/api/v1/auth/logout", None, token)
    expect("logout", status in (200, 204), status)
    print("\nFAILED: " + ", ".join(failures) if failures else "\nAll reference behaviours held.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
