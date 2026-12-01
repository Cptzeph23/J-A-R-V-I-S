# Pinned Versions

Verified: 2026-10-20 with `pip index versions <pkg>` against PyPI, then `pip check` (no broken requirements) and the full test suite on Python 3.13.16.
Source of truth for pins: `backend/requirements/*.txt`. Re-verify at the start of each phase that adds dependencies.

## Runtime (`requirements/base.txt`)

| Package | Pinned | Role |
|---|---|---|
| Django | 6.1.2 | Web framework |
| djangorestframework | 3.18.3 | REST API |
| celery | 5.6.3 | Background jobs (pulls kombu 5.6.2) |
| redis (client) | 8.1.0 | Cache, broker, health check |
| psycopg[binary] | 3.3.6 | PostgreSQL driver |
| structlog | 26.1.0 | Structured logging |
| drf-spectacular | 0.30.0 | OpenAPI 3.1 generation |
| PyJWT | 2.15.1 | Access tokens (HS256, explicit algorithm allow-list); added Phase 2, version re-checked 2026-10-22 |
| argon2-cffi | 25.1.0 | Argon2 password hashing (primary hasher); added Phase 2, version re-checked 2026-10-22 |
| pydantic | 2.14.2 | Tool input schemas and validation (Phase 5); verified with `pip index versions` and `pip check` on 2026-10-30. Pulls pydantic-core 2.50.2 |
| cryptography | 50.0.2 | AES-256-GCM sealing of OAuth tokens and mail subjects (Phase 6); verified with `pip index versions` and `pip check` on 2026-11-13 |

## Production only (`requirements/prod.txt`)

| Package | Pinned |
|---|---|
| gunicorn | 26.2.0 |

## Development and CI (`requirements/dev.txt`)

| Package | Pinned |
|---|---|
| pytest | 9.1.1 |
| pytest-django | 4.14.0 |
| pytest-cov | 7.1.0 |
| hypothesis | 6.170.5 |
| factory-boy | 3.3.3 |
| ruff | 0.17.1 |
| mypy | 2.4.0 |
| django-stubs | 6.1.2 |
| djangorestframework-stubs | 3.18.1 |
| pip-audit | 2.10.1 |
| bandit | 1.9.4 |

## Infrastructure used for verification

| Component | Version |
|---|---|
| Python | 3.13.16 |
| PostgreSQL | 16 |
| Redis | server available locally (version not recorded); CI uses `redis:7` |

## Web client (Phase 10, verified 2026-11-25 on npm)

| Package | Version |
|---|---|
| Node | 22.23.5 |
| react, react-dom | 19.3.1 |
| react-router-dom | 7.18.6 |
| typescript | 5.9.3 (7.x deliberately not used) |
| vite / @vitejs/plugin-react | 7.3.8 / 5.2.0 |
| vitest / jsdom | 5.1.1 / 31.0.1 |
| @testing-library/react, user-event, jest-dom | 16.3.3, 14.6.13, 8.0.0 |
| msw | 3.0.7 |
| @playwright/test | 1.63.0 (matches the installed Chromium) |
| eslint / typescript-eslint / react-hooks plugin | 10.15.0 / 8.74.0 / 7.1.1 |
| openapi-typescript | 7.13.0 |

## Social (Phase 13)

| Item | Value |
|---|---|
| Meta Graph API version | v26.0 (default in settings; taken from secondary sources and NOT verified against Meta's changelog; confirm in your app dashboard) |

## Known limitations

- Pins are not hash-locked (`pip-audit` warns about this). Hash-pinning is a Phase 14 hardening task.
- Packages deferred to later phases and NOT yet chosen: `cryptography` for field-level encryption (needed with OAuth tokens in Phase 6; latest seen on PyPI 2026-10-22 was 50.0.2, unpinned), Google API client (Phase 6), FCM client (Phase 8). Each is verified when its phase starts.
- Phase 2 replaced the planned `djangorestframework-simplejwt` with PyJWT directly (see ADR-011).
- CI workflows have not yet run on GitHub; action versions (`checkout@v4`, `setup-python@v5`) must be verified on first run.


Note (2026-10-30): the Anthropic Python SDK is deliberately not a dependency. Its latest major version (2.x) was not verified against the Messages API from this environment, so the adapter (`apps/agent/llm/anthropic_client.py`) speaks the documented HTTPS wire format with the standard library only.

## Phase 14 tooling (2026-11-30)
| Item | Version | Note |
|---|---|---|
| gunicorn | 26.2.0 | installed and run in the load test and the local deploy drill |
| shellcheck (via PyPI `shellcheck-py`) | 0.11.0 | lint for `infra/**/*.sh`, `scripts/*.sh`; not a project dependency |
| age / pg_dump / PostgreSQL | as installed in the workspace (age, PostgreSQL 16) | backup scripts; exact age version not recorded |
| nginx | not installed | `infra/nginx/jarvis.conf` has never been parsed by nginx |
