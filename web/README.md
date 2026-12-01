# J.A.R.V.I.S web client

React 19 + TypeScript 5.9 + Vite 7. Talks only to the backend API (`/api/v1`). Node >= 22.12.

## Commands
| Command | Purpose |
|---|---|
| `npm ci` | install pinned dependencies |
| `npm run dev` | dev server; proxies `/api` to `JARVIS_BACKEND` (default `http://127.0.0.1:8000`) |
| `npm run check` | lint, typecheck, API-type drift check, unit/component tests, production build |
| `npm run test:e2e` | Playwright end-to-end tests against a mocked API (needs Chromium; `npx playwright install chromium` if absent) |
| `npm run types` | regenerate `src/api/schema.d.ts` from `docs/api/openapi.yaml` after `make schema` |

## Layout
- `src/api`: typed client (single-flight refresh, error envelope, idempotency keys), SSE reader, generated schema.
- `src/auth`: in-memory access token, refresh token in `sessionStorage`, device id in `localStorage`.
- `src/features`: login, dashboard, chat, approvals, integrations, notifications, settings and privacy.
- `src/lib`: exact money formatting (string/BigInt, no floats), time helpers.

## Security rules enforced here
- No `dangerouslySetInnerHTML` (ESLint error). Model and merchant text renders as text.
- Approving an action echoes the server `payload_sha256`; tainted workflows show a warning.
- OAuth `authorization_url` must be https on a Google host before the browser is sent there.
- Strict CSP in `infra/nginx/jarvis.conf` (no inline script or style).

See `docs/adr/ADR-016-web-client.md`.
