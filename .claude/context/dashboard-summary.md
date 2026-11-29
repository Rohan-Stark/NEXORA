# Dashboard summary

Code: `dashboard/`. Docs: `docs/architecture/dashboard-design.md`, `ui-information-architecture.md`,
`observability-ui.md`, `docs/api/cluster.md`. Decisions DM-0045 to DM-0049.

- **Flow:** page (Server Component) -> view (client) -> hook (`hooks/queries.ts`) -> `services/api.ts` (Axios +
  Zod) -> `/api/coordinator/*` (route handler) -> coordinator. The route handler adds the operator token from
  `NEXORA_OPERATOR_TOKEN` and allows only console operations (`lib/proxy.ts`); agent-facing endpoints are 403.
- **Contract:** `src/lib/schemas.ts` mirrors `coordinator/schemas/*`. A new field or enum value in the coordinator
  needs the schema updated, or the UI reports `CONTRACT_MISMATCH`.
- **Coordinator endpoints used:** `GET /health`, `/cluster/summary`, `/nodes`, `/nodes/{id}`, `/tasks`,
  `/tasks/{id}`, `/tasks/{id}/logs`, `/scheduler/status`, `/scheduler/metrics`, `/scheduler/history`,
  `/scheduler/explanations/{task_id}`; `POST /tasks`.
- **Rules to keep:** no mock or hard-coded data in the UI; every state (loading, empty, error, stale-with-error)
  is shown explicitly; status is never colour alone; HTTP only in `services/api.ts`; the token never reaches the
  browser; charts are `figure`s with a text summary and non-focusable drawings.
- **Tests:** `npm run test:coverage` (Vitest + MSW, gate 80 % lines / 75 % branches; `src/app/**` excluded and
  covered by Playwright). `npm run e2e` needs PostgreSQL, Redis, Python and `NEXORA_TEST_*` variables; it builds
  nothing itself, run `npm run build` first (with `NEXT_PUBLIC_REFRESH_INTERVAL_MS=2000`).
- **Gotchas:** `NEXT_PUBLIC_*` is fixed at build time; the Playwright coordinator uses database
  `nexora_dashboard_e2e` and Redis prefix `dashboard-e2e:`; the task `name` filter is an exact match; a node's
  GPU is exclusive, so seed only one GPU task at a time; recharts inside `aria-hidden` needs
  `accessibilityLayer={false}` and `rootTabIndex={-1}` on `Pie`.
