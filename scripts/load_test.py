"""Closed-loop load test using only the standard library.

    LOAD_PASSWORD='...' python scripts/load_test.py --base http://127.0.0.1:8000 \\
        --email loadtest@example.invalid --concurrency 8 --duration 30

Each virtual user loops over a weighted mix of requests, back to back (no think time), against a
dataset made by scripts/seed_dev_data.py. It logs in once (login is throttled and slow by design)
and reuses the access token. Output is a JSON report on stdout; the exit code is 1 when the
p95 budget or the error budget is exceeded.

Numbers from this script describe the machine it ran on. They are not a capacity claim.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import random
import statistics
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse


@dataclass
class Sample:
    name: str
    millis: float
    status: int


@dataclass(eq=False)
class Worker(threading.Thread):
    base: str
    token: str
    deadline: float
    account_id: str
    seed: int
    samples: list[Sample] = field(default_factory=list)

    def __post_init__(self) -> None:
        super().__init__(daemon=True)
        self.rng = random.Random(self.seed)  # noqa: S311  (workload shape, not security)
        parts = urlparse(self.base)
        self.conn = http.client.HTTPConnection(parts.hostname or "127.0.0.1", parts.port or 80)

    def call(
        self, name: str, method: str, path: str, body: dict[str, object] | None = None
    ) -> None:
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        payload = None
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
            headers["Idempotency-Key"] = str(uuid.uuid4())
        started = time.perf_counter()
        try:
            self.conn.request(method, path, body=payload, headers=headers)
            response = self.conn.getresponse()
            response.read()
            status = response.status
        except (OSError, http.client.HTTPException):
            status = 0
            self.conn.close()
        self.samples.append(Sample(name, (time.perf_counter() - started) * 1000, status))

    def _window(self) -> str:
        end = datetime.now(UTC).date() - timedelta(days=self.rng.randrange(0, 600))
        start = end - timedelta(days=self.rng.choice([7, 30, 90]))
        return f"range=custom&from={start.isoformat()}&to={end.isoformat()}"

    def run(self) -> None:
        mix = [
            (
                30,
                "dashboard_summary_cold",
                lambda: self.call(
                    "dashboard_summary_cold", "GET", f"/api/v1/dashboard/summary?{self._window()}"
                ),
            ),
            (
                10,
                "dashboard_summary_cached",
                lambda: self.call(
                    "dashboard_summary_cached", "GET", "/api/v1/dashboard/summary?range=month"
                ),
            ),
            (
                15,
                "dashboard_spending_cold",
                lambda: self.call(
                    "dashboard_spending_cold", "GET", f"/api/v1/dashboard/spending?{self._window()}"
                ),
            ),
            (
                25,
                "transactions_page",
                lambda: self.call(
                    "transactions_page", "GET", "/api/v1/finance/transactions?limit=50"
                ),
            ),
            (
                5,
                "monthly_report",
                lambda: self.call(
                    "monthly_report",
                    "GET",
                    f"/api/v1/finance/reports/monthly?month=2026-{self.rng.randrange(1, 11):02d}",
                ),
            ),
            (
                10,
                "create_transaction",
                lambda: self.call(
                    "create_transaction",
                    "POST",
                    "/api/v1/finance/transactions",
                    {
                        "account": self.account_id,
                        "amount": {
                            "amount_minor": -self.rng.randrange(100, 900_000),
                            "currency": "KES",
                        },
                        "posted_on": datetime.now(UTC).date().isoformat(),
                        "description": "load",
                    },
                ),
            ),
            (5, "health", lambda: self.call("health", "GET", "/api/v1/health/live")),
        ]
        weights = [m[0] for m in mix]
        while time.monotonic() < self.deadline:
            self.rng.choices(mix, weights=weights)[0][2]()


def request_json(
    base: str, method: str, path: str, body: dict[str, object] | None = None, token: str = ""
) -> tuple[int, dict[str, object]]:
    parts = urlparse(base)
    conn = http.client.HTTPConnection(parts.hostname or "127.0.0.1", parts.port or 80, timeout=30)
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = json.dumps(body) if body is not None else None
    if payload:
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=payload, headers=headers)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, json.loads(data) if data else {}


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * len(ordered)) - 1))
    return ordered[index]


def summarize(samples: list[Sample], elapsed: float) -> dict[str, object]:
    by_name: dict[str, list[Sample]] = {}
    for s in samples:
        by_name.setdefault(s.name, []).append(s)
    rows: dict[str, object] = {}
    for name, items in sorted(by_name.items()):
        times = [s.millis for s in items]
        rows[name] = {
            "count": len(items),
            "errors": sum(1 for s in items if s.status == 0 or s.status >= 500),
            "non_2xx": sum(1 for s in items if not 200 <= s.status < 300),
            "p50_ms": round(statistics.median(times), 1),
            "p95_ms": round(percentile(times, 95), 1),
            "p99_ms": round(percentile(times, 99), 1),
            "max_ms": round(max(times), 1),
        }
    all_times = [s.millis for s in samples]
    return {
        "requests": len(samples),
        "requests_per_second": round(len(samples) / elapsed, 1),
        "server_errors": sum(1 for s in samples if s.status == 0 or s.status >= 500),
        "overall_p95_ms": round(percentile(all_times, 95), 1),
        "per_endpoint": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default="loadtest@example.invalid")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--duration", type=int, default=30)
    parser.add_argument("--p95-budget-ms", type=float, default=500.0)
    args = parser.parse_args()

    password = os.environ.get("LOAD_PASSWORD", "")
    if not password:
        print("Set LOAD_PASSWORD in the environment.", file=sys.stderr)
        return 2

    status, login = request_json(
        args.base,
        "POST",
        "/api/v1/auth/login",
        {
            "email": args.email,
            "password": password,
            "device": {"platform": "desktop", "name": "load-test"},
        },
    )
    if status != 200:
        print(f"Login failed: HTTP {status}", file=sys.stderr)
        return 2
    token = str(login["access_token"])
    status, accounts = request_json(args.base, "GET", "/api/v1/finance/accounts", token=token)
    account_id = str(accounts["results"][0]["id"])  # type: ignore[index]

    deadline = time.monotonic() + args.duration
    workers = [
        Worker(args.base, token, deadline, account_id, seed=i) for i in range(args.concurrency)
    ]
    started = time.perf_counter()
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    elapsed = time.perf_counter() - started

    report = summarize([s for w in workers for s in w.samples], elapsed)
    report["config"] = {"concurrency": args.concurrency, "duration_s": args.duration}
    print(json.dumps(report, indent=2))
    over_budget = float(report["overall_p95_ms"]) > args.p95_budget_ms  # type: ignore[arg-type]
    return 1 if over_budget or report["server_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
