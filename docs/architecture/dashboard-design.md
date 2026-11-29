# Dashboard design

The dashboard (`dashboard/`) is the operator's console for Nexora: what the cluster is, what it is doing, and what
is wrong. It shows only what the coordinator reports. Decisions: DM-0047, DM-0048, DM-0049.

```mermaid
flowchart LR
    B[Browser] -->|same origin| P["Next.js route handler<br/>/api/coordinator/*"]
    P -->|"Bearer operator token<br/>(server env only)"| C[Coordinator API]
    C --> PG[(PostgreSQL)]
    C --> R[(Redis)]
    A[Agents] -->|heartbeats, results, logs| C
```

## Stack

Next.js 15 (App Router), React 19, TypeScript (strict), Tailwind CSS 3, a small shadcn/ui-style component set
(Radix primitives and `class-variance-authority`), TanStack Query 5, Axios, Zod, React Hook Form, Recharts and
Lucide icons. Tests: Vitest, Testing Library, Mock Service Worker, Playwright and axe.

## Layers

| Layer | Location | Rule |
|-------|----------|------|
| Routes | `src/app/**/page.tsx` | Server Components: set metadata, read route params, render one view. `/logs` and `/scheduler` are wrapped in `Suspense` because they read the query string |
| Views | `src/views/*` | Client components: one per page; compose hooks and components; own the page's filters |
| Components | `src/components/*` | The design system (below); presentational, no fetching, except `LogViewer` and the app shell's connection indicator |
| Hooks | `src/hooks/queries.ts` | TanStack Query hooks, query keys, polling, incremental log reading |
| Service | `src/services/api.ts` | The only module that talks HTTP; builds requests, validates responses, normalises errors |
| Contract | `src/lib/schemas.ts` | Zod schemas mirroring `coordinator/schemas/*`; types are inferred from them |
| Server | `src/lib/proxy.ts`, `src/app/api/coordinator/[...path]/route.ts` | Allow-list and token injection |

## The proxy and the token

The operator token is read from `NEXORA_OPERATOR_TOKEN` on the dashboard server and added to each upstream request.
The browser never sends, receives or stores it (an end-to-end test asserts that no browser request carries an
`Authorization` header and that no page contains the token prefix). The proxy forwards only the operations the
console needs, so a browser (or script) that can reach the dashboard cannot register nodes, send heartbeats,
report results or write logs through it:

| Allowed | Refused (403, `NOT_ALLOWED`) |
|---------|------------------------------|
| `GET` of `health`, `cluster/*`, `nodes[/id]`, `tasks[/id[/logs]]`, `scheduler/*` | `POST` to `nodes/register`, `nodes/heartbeat`, `tasks/{id}/started`, `.../result`, `.../logs` |
| `POST /tasks`, `POST /scheduler/evaluate` | Any other method, any other root (for example `openapi.json`), `.` or `..` segments |

If the coordinator is unreachable the proxy answers 502 (`COORDINATOR_UNREACHABLE`), if it is too slow 504
(`COORDINATOR_TIMEOUT`), and if the server environment is incomplete 500 (`DASHBOARD_NOT_CONFIGURED`), each in the
coordinator's error envelope so the UI treats them uniformly. There is no user authentication, RBAC or
multi-tenancy (out of scope): bind the dashboard to a trusted network.

## Data flow

1. A view calls a hook; the hook calls a function in `services/api.ts` through Axios (`/api/coordinator/...`).
2. The response is parsed by its Zod schema. A mismatch raises `ApiError` with code `CONTRACT_MISMATCH`.
3. Failures of every kind (HTTP error envelope, non-envelope error, timeout, network, contract) become `ApiError`;
   `QueryView` shows a loading state, an error with advice, the correlation id and a Retry button, or the data. If
   data is already on screen and a refresh fails, the data stays and an error banner appears above it.
4. Queries poll every `NEXT_PUBLIC_REFRESH_INTERVAL_MS` (default 5000, minimum 1000). Retries use exponential
   back-off and only for network and 5xx errors.

Lists use the coordinator's keyset cursors (`useInfiniteQuery`, "Load more"). Logs are read incrementally with
`after_seq`, appended to the cached lines (capped at 20 000), and restart from the beginning if a newer attempt
begins. Task submission sends an `Idempotency-Key` that is regenerated after a rejection.

## Design system

| Component | Purpose |
|-----------|---------|
| `SummaryCard`, `MetricCard`, `Stat` | A headline figure (optionally a link); a titled region for a chart or group of figures; one labelled value |
| `NodeCard`, `TaskCard`, `HealthCard` | A node with live usage and reservation; a task; one health signal |
| `NodeTable`, `TaskTable`, `LogsTable`, `PlacementTable` | The four tables, each with its own empty state |
| `StatusBadge` | Node, task, placement, health, check and log-level states; text plus a distinct mark, never colour alone |
| `ResourceBar` | A `progressbar` with value text; amber at 75 %, red at 90 % |
| `Timestamp` | Relative time that refreshes itself, exact time in the tooltip |
| `LoadingState`, `EmptyState`, `ErrorState`, `QueryView`, `ErrorBoundary` | Every non-data state; a broken chart cannot take down its page |
| `charts.tsx` | Utilisation per node, task trend, scheduler activity, status distribution, cluster capacity, node history |

Charts are `figure`s whose accessible name carries the figures ("Task status distribution. success 4, failed 1");
the drawing itself is hidden from assistive technology and not focusable.

## Accessibility

Landmarks (`nav`, `main`), a skip link, `aria-current` on the active page, labelled form controls with error text
tied to the field, regions named by their titles, tables with captions and scoped headers, `role="log"` for log
output, status never signalled by colour alone, and a contrast-checked palette in light and dark. Every page is
checked with axe in the end-to-end suite; serious or critical findings fail the build.

## Configuration

| Variable | Where | Meaning |
|----------|-------|---------|
| `NEXORA_COORDINATOR_URL` | server | Base URL of the coordinator |
| `NEXORA_OPERATOR_TOKEN` | server | Operator bearer token (never sent to the browser) |
| `NEXT_PUBLIC_REFRESH_INTERVAL_MS` | build time | Polling interval, default 5000 |

## Limits

- Polling, not push: a change shows up within one interval.
- The 24 h and 7 d activity series come from the coordinator's task and placement tables; there is no separate
  metrics store (R-06), so utilisation history is per node and as long as heartbeat retention.
- The scheduler page's counters are those of the coordinator process that answered (DM-0046).
