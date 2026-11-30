# Performance measurements (Phase 14)

Method: `scripts/seed_dev_data.py` then `scripts/load_test.py` (stdlib, closed loop, no think time).
Raw reports: `docs/perf/2026-11-30-run1.json`, `run2.json`.

## What was measured

| Item | Value |
|---|---|
| Dataset | 1 user, 8 accounts, 50,000 transactions over 730 days, 20,000 call records, PostgreSQL 16 |
| Server | gunicorn 26.2.0, 3 workers x 2 threads (gthread), Django settings = dev with `DEBUG=False` |
| Machine | 2 vCPU, 8 GB RAM container; Postgres, Redis, gunicorn and the load generator all on it |
| Load | 8 concurrent virtual users, 60 s per run, 2 runs; one login, token reused |
| Mix (weights) | dashboard summary custom range 30, summary `month` 10, spending custom range 15, transactions page (limit 50) 25, monthly report 5, create transaction (new Idempotency-Key) 10, health 5 |

Custom-range dashboard requests use a random window (7, 30 or 90 days) ending within the last 600
days, so most are cache misses. The two runs wrote about 880 transactions into the seeded dataset.

## Results

| Run | Requests | Req/s | Server errors | Overall p95 |
|---|---|---|---|---|
| 1 | 4,476 | 74.4 | 0 | 301 ms |
| 2 | 4,472 | 74.3 | 0 | 292 ms |

| Endpoint (run 2) | p50 | p95 | p99 |
|---|---|---|---|
| dashboard summary, custom range | 124 ms | 365 ms | 462 ms |
| dashboard summary, `month` | 104 ms | 254 ms | 370 ms |
| dashboard spending, custom range | 101 ms | 312 ms | 402 ms |
| transactions page | 40 ms | 175 ms | 271 ms |
| monthly report | 136 ms | 322 ms | 476 ms |
| create transaction | 62 ms | 189 ms | 317 ms |
| health | 11 ms | 102 ms | 188 ms |

Budget (PRD section 12): API p95 under 500 ms. Met in this workload (overall p95 292-301 ms; the
worst endpoint p95 was 365 ms).

## Limits of this evidence

- Load generator and server share two cores, so latency here is pessimistic for the server and
  optimistic about network cost (loopback). It says nothing about a different VPS.
- One user's data. Single-owner is the product's shape, but a larger dataset (for example five
  years, 500k rows) has not been measured.
- The agent endpoints and the LLM provider were not load tested: latency there is dominated by
  the hosted model, and no live provider was called. Cost per agent task is not measured.
- Not measured: sustained soak over hours, memory growth, Celery throughput under backlog,
  nginx in front (not installed here).
- The first run before the range-parameter fix is discarded: custom ranges had silently fallen
  back to "today", so that run overstated cache hits. Both reported runs use the corrected script.

## Reproduce

```
createdb jarvis_load && DB_NAME=jarvis_load python manage.py migrate
DB_NAME=jarvis_load SEED_PASSWORD=... python ../scripts/seed_dev_data.py
DB_NAME=jarvis_load gunicorn config.wsgi -b 127.0.0.1:8000 -w 3 --threads 2 --worker-class gthread
LOAD_PASSWORD=... python scripts/load_test.py --concurrency 8 --duration 60
```
