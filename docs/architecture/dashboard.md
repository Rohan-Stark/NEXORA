# Dashboard

The chapter view of the operations console. Deeper pages: [dashboard design](dashboard-design.md),
[UI information architecture](ui-information-architecture.md) and [observability in the UI](observability-ui.md).

## Job

Answer three operator questions without opening a terminal: **what is the state of the fleet**, **what is happening to
my task**, and **why was it placed there (or not)**.

## Shape

```mermaid
flowchart LR
    B["Browser<br/>React, TanStack Query"] -- "same-origin<br/>/api/coordinator/*" --> H["Route handler<br/>allow-list + CSRF checks<br/>adds the operator token"]
    H --> C["Coordinator API"]
```

| Concern | Decision |
|---------|----------|
| Where the token lives | Only on the dashboard server; the browser never sees it (DM-0047) |
| What the proxy permits | An allow-list of console operations; `POST` requires a JSON content type and no cross-site origin signal |
| Data layer | Axios, every response parsed by a Zod schema, so a contract drift is a visible error rather than a blank cell |
| Freshness | Polling, 5 s by default (`NEXT_PUBLIC_REFRESH_INTERVAL_MS`); a stale or failed read is shown, never silently hidden (DM-0048) |
| One aggregated read | `GET /cluster/summary` feeds the overview so the page is one request, not twenty (DM-0046) |
| Pages | Overview, Nodes, Node detail, Tasks, Task detail (logs, result, placement), Scheduler, Health |
| Accessibility | Semantic landmarks, keyboard navigation, status never conveyed by colour alone; axe checks run in CI |

## Task submission and live logs

The **New task** form validates against the same constraints as the API (image reference, resources, timeout) and sends
an idempotency key, so a double click creates one task. Task detail follows the log with `after_seq` polling and shows
platform events (assignment, start, retries, failover) on the same timeline.

## Verified

184 component and view tests (99.7 % line coverage), 52 Playwright tests against a real coordinator and a production
build including keyboard, accessibility and failure states (51 passed in the last full run; the miss was a page-timing
median on a memory-starved machine), plus the dashboard flow in the whole-system e2e suite. Page-load and API timings are
in the [benchmark reports](../testing/benchmark-reports.md).

## Limits worth knowing

No sign-in (single trusted operator), no push updates (polling) and no role separation. See the [security review](../security-review.md) and the [roadmap](../product/roadmap.md).
