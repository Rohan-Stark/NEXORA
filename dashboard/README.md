# dashboard

The operator's console for Nexora: cluster overview, nodes, tasks, logs, scheduler and health. Everything on
screen comes from the coordinator's API; nothing is mocked or hard-coded.

- **Stack:** Next.js 15 (App Router), React 19, TypeScript (strict), Tailwind 3, Radix primitives, TanStack Query,
  Axios, Zod, React Hook Form, Recharts, Lucide.
- **Design:** [Dashboard design](../docs/architecture/dashboard-design.md),
  [UI information architecture](../docs/architecture/ui-information-architecture.md),
  [Observability in the UI](../docs/architecture/observability-ui.md); decisions DM-0047 to DM-0049.
- **Scope:** no authentication, RBAC or multi-tenancy: anyone who can reach the dashboard acts as the operator.
  Bind it to a trusted network.

## Run it

You need a running coordinator (see the coordinator README) and its operator token.

```bash
cd dashboard
cp .env.example .env.local          # set NEXORA_COORDINATOR_URL and NEXORA_OPERATOR_TOKEN
npm ci
npm run dev                         # http://localhost:3000
# production
npm run build && npm start
```

| Variable | Meaning |
|----------|---------|
| `NEXORA_COORDINATOR_URL` | Coordinator base URL, server side (default in `.env.example`: `http://127.0.0.1:8000`) |
| `NEXORA_OPERATOR_TOKEN` | Operator bearer token, **server side only**; never sent to the browser |
| `NEXT_PUBLIC_REFRESH_INTERVAL_MS` | Polling interval, default 5000, minimum 1000; fixed at build time |

The browser only talks to `/api/coordinator/*`, a route handler that adds the token and forwards an allow-list
of console operations. If the page says "Dashboard is not configured", the two server variables are missing.

## Layout

```
src/app/         routes (Server Components) and the proxy route handler
src/views/       one client view per page
src/components/  design system: cards, tables, badges, charts, states
src/hooks/       TanStack Query hooks (polling, pagination, incremental logs)
src/services/    api.ts: the only HTTP module
src/lib/         schemas.ts (Zod contract), proxy rules, formatting
tests/           Vitest: unit/ and integration/ (views against MSW)
e2e/             Playwright against a real coordinator
```

## Tests

```bash
npm run lint && npm run typecheck
npm run test:coverage               # Vitest; gate 80 % lines, 75 % branches
```

End-to-end tests start a real coordinator (`e2e/coordinator.py`) on a throwaway PostgreSQL database and a
prefixed Redis keyspace, seed it through the public API, and drive the production build in Chromium:

```bash
pip install -e ../coordinator -r ../infra/requirements/dev.txt     # once, in the repository's venv
npx playwright install chromium                                    # once
export NEXORA_TEST_DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:5432/postgres
export NEXORA_TEST_REDIS_URL=redis://127.0.0.1:6379/14
NEXT_PUBLIC_REFRESH_INTERVAL_MS=2000 npm run build
npm run e2e
```

`E2E_PYTHON` selects the Python interpreter (default: the repository's `.venv`); `E2E_PERF_FACTOR` relaxes the
page-readiness budgets (2 s for the dashboard, 500 ms elsewhere) on a slow machine.
