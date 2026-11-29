# Observability in the UI

What the console shows to answer "is it working", where each figure comes from, and what it does not claim.

## Signals and their sources

| Signal | Shown on | Source | Meaning and caveats |
|--------|----------|--------|---------------------|
| Coordinator status, version, round trip | header, `/health` | `GET /health` | `ok`, `degraded` (Redis down) or `unavailable` (PostgreSQL down, HTTP 503 with a body). The round trip is measured in the browser through the proxy; above 1 s it is flagged slow |
| PostgreSQL / Redis checks | `/health` | `GET /health` | Redis failure leaves the coordinator working on PostgreSQL (DM-0017) |
| Nodes online, busy, offline | `/dashboard` | `GET /cluster/summary` | Offline is set by the liveness sweeper after `liveness_offline_after_seconds` |
| Stale nodes | `/dashboard`, `/health` | `GET /cluster/summary` | Not yet offline, but no heartbeat for twice the heartbeat interval: an early warning (DM-0046) |
| Recovered nodes | `/health` | `GET /cluster/summary` | Alive and changed status in the last 30 minutes |
| CPU and memory utilisation | `/nodes`, `/dashboard`, node detail | `GET /nodes`, `GET /nodes/{id}?history_minutes=` | The agent's latest heartbeat; history is as long as heartbeat retention |
| Capacity: reserved and available | `/dashboard` | `GET /cluster/summary` | Reservation based (what the scheduler can place), not measured load |
| Task counts and trend | `/dashboard` | `GET /cluster/summary` | Counts by current status; the trend counts creation and completion times per bucket |
| Scheduler loop, last cycle | `/scheduler`, `/health` | `GET /scheduler/status` | Per coordinator process; a lapsed loop shows as degraded |
| Decision counters and timings | `/scheduler` | `GET /scheduler/metrics` | In-process since the coordinator started |
| Placement history and explanations | `/scheduler`, task detail | `GET /scheduler/history`, `GET /scheduler/explanations/{id}` | Stored decisions; each node's filters and score components |
| Task result, failure category, container facts | task detail | `GET /tasks/{id}` | Reported by the agent (DM-0043) |
| Log lines | task detail, `/logs` | `GET /tasks/{id}/logs` | Incremental by sequence number; truncation and completion are reported |

## Freshness

Everything polls every `NEXT_PUBLIC_REFRESH_INTERVAL_MS` (5 s by default). A relative time ("12s ago") refreshes
itself every 15 s and carries the exact time in its tooltip. Charts redraw only when data changes. When a refresh
fails the last data stays visible with an error banner, so an operator never reads a blank screen during an outage.

## What the console never does

It does not synthesise numbers: an empty cluster shows "No nodes yet", a node without a heartbeat shows "no data",
a history with no samples says so. It does not hide errors: the coordinator's own message, its code and its
correlation id are on screen, and the correlation id matches the coordinator's logs. It does not turn colour into
the only signal.

## Investigating with it

| Symptom | Where to look |
|---------|---------------|
| A task stays queued | Task detail, Placement: candidates and rejection codes; `/scheduler` for the decision and its explanation |
| A task failed | Task detail, Result (exit code, category, suggested action), then Logs |
| A node looks dead | `/health`: stale then unresponsive; node detail: last seen, status since, utilisation history |
| Everything is slow | `/health` round trip; `/scheduler` placement timings (p95) |
| The dashboard shows an error banner | The code and correlation id; `COORDINATOR_UNREACHABLE` means the dashboard server cannot reach the coordinator, `SERVICE_UNAVAILABLE` that the coordinator lost PostgreSQL |
