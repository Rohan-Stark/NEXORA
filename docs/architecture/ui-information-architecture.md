# UI information architecture

Who uses the console, what they need to know first, and where each answer lives.

## Users and questions

The only user is the operator. Their questions, in the order they ask them:

1. Is the platform healthy? (header indicator, `/health`)
2. Do I have capacity? How loaded are the nodes? (`/dashboard`, `/nodes`)
3. What is running, queued, failing? (`/dashboard`, `/tasks`)
4. Why did this task fail, or why is it not running? (`/tasks/[id]`, `/logs`, `/scheduler`)
5. Run something. (`/tasks/new`)

## Sitemap

```mermaid
flowchart TD
    D["/dashboard<br/>overview"] --> N["/nodes"]
    D --> T["/tasks"]
    D --> H["/health"]
    D --> S["/scheduler"]
    N --> ND["/nodes/[id]"]
    T --> TD["/tasks/[id]"]
    T --> TN["/tasks/new"]
    TD --> L["/logs?task="]
    TD --> S2["/scheduler?task="]
    ND --> TD
    S --> TD
    S --> ND
    H --> ND
    H --> TD
```

Every entity is linked wherever it is named: a node hostname opens the node, a task name opens the task.

## Pages

| Page | Answers | Contents |
|------|---------|----------|
| `/dashboard` | The state of the cluster at a glance | Eight summary cards (nodes online, offline or stale, running, queued, succeeded, failed, CPU and memory available); node utilisation, cluster capacity, task execution trend, task status, scheduler activity; recent registrations, executions, failures and scheduler decisions; time window selector |
| `/nodes` | Which machines exist and how loaded they are | Filters (status, OS, GPU); table or cards with live CPU, memory, reservation and last seen; Load more |
| `/nodes/[id]` | One machine in depth | Hardware, agent, allocation, current CPU / memory / disk / GPU, utilisation history with window selector, the tasks placed there |
| `/tasks` | Everything submitted | Filters (status, exact name); table with status, priority, node, created, runtime; New task; Load more |
| `/tasks/[id]` | One task end to end | Definition, requirements, timeline, result (exit code, failure category, container details, suggested action), placement and why, status history, live logs |
| `/tasks/new` | Run something | Form: name, image, command, environment, CPU, memory, OS, GPU, timeout, attempts, priority; client validation plus the coordinator's own messages on the field |
| `/logs` | What did it print | Task picker (deep-linkable), level, stream and text filters, follow mode, truncation and completion notes |
| `/scheduler` | How placement is going | Loop status, strategy, weights, decision counters and timings, activity chart, history with outcome filter, per-decision explanation (filters, scores) |
| `/health` | Is it working, and where is it not | Coordinator, PostgreSQL, Redis, scheduler; liveness thresholds; unresponsive, stale and recovered nodes; recent failures |

## Navigation

Sidebar (header links on narrow screens) in the order Dashboard, Nodes, Tasks, Logs, Scheduler, Health. The header
carries the coordinator's live status and the refresh interval on every page. Filter state lives in the page; the
two cross-page selections (`/logs?task=`, `/scheduler?task=`) live in the URL so a link can be shared.

## Status vocabulary

| Kind | Values |
|------|--------|
| Node | online, busy, offline |
| Task | created, queued, assigned, running, success, failed |
| Placement | placed, unschedulable |
| Health | ok, degraded, unavailable (checks: ok, error) |
| Log level | debug, info, warning, error |

Each is shown as text with a distinct mark and a tone (success, info, warning, danger, neutral).

## Empty, loading and error states

| Situation | What is shown |
|-----------|---------------|
| First load | Skeleton rows with a polite status announcement |
| No nodes, tasks, history, logs | A specific message saying why and what to do (for example "Start an agent") |
| A filter matches nothing | "No node matches these filters", with Clear filters |
| Refresh fails with data on screen | The data stays; an error banner appears above it |
| Request fails with no data | Title, the coordinator's message, advice, status code, correlation id, Retry |
| Unknown node, task or page | The coordinator's not-found message, or the not-found page |
