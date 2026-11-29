# Architecture summary

Authoritative detail: `docs/architecture/` and `/DECISIONS.md`. Decisions DM-0010 to DM-0022 are Proposed
until G1 approval.

Prompt 2 authorized the coordinator slice of this design. DM-0023 and DM-0024 distinguish the delivered
control plane from the future agents and scheduler below. See `docs/api/coordinator.md` for the runtime.

- **Topology:** one coordinator, many agents, one dashboard; PostgreSQL authoritative, Redis disposable
  (DM-0011).
- **Connectivity:** agents initiate every request; HTTP/JSON; work and stop orders ride on heartbeat
  responses every 5 s (DM-0010, DM-0013). Tailscale at host level (DM-0008).
- **Coordinator modules:** `api`, `nodes`, `heartbeats`, `tasks`, `scheduler`, `logs` (DM-0012, DM-0022);
  cross-module changes share a transaction. Workers (scheduler, liveness sweeper, task sweeper, janitor)
  are single-active via PostgreSQL advisory locks.
- **Data:** six tables (`nodes`, `heartbeats`, `tasks`, `task_logs`, `execution_results`, `task_events`);
  `owner_scope` on nodes and tasks (DM-0014, DM-0018).
- **State machines:** node `online`/`busy`/`offline`; task `created`..`success`/`failed` with `attempt`
  fencing and opt-in retry (DM-0015, DM-0016).
- **Liveness:** Redis hot state, PostgreSQL sampled every 30 s, offline only when both sources are stale
  (DM-0017).
- **Scheduling:** implemented in `services/scheduler/` (DM-0033 to DM-0037): pure engine (filter, score, select,
  explain), reservations not measured usage, weighted score, FIFO without head-of-line blocking, failover returns
  tasks to `queued` (reason `reassigning`) and excludes the failed node.
- **Logs:** PostgreSQL with caps and retention (DM-0020).
- **Execution:** each task runs in its own hardened Docker container (Phase 5, DM-0038 to DM-0044); the local process engine remains behind the `ExecutionEngine` interface for development
  (DM-0030). The agent is `nexora_agent` (DM-0025): one asyncio loop, heartbeat-as-poll (DM-0026), loopback
  health endpoint (DM-0027), JSON local state (DM-0028), ordered outbox and retry (DM-0029), collector
  statuses (DM-0031).
- **Shared code:** only through `shared/`; components do not import each other.
- **Still open:** metrics storage, agent packaging.
- **Dashboard (Phase 6):** Next.js 15 App Router; browser -> same-origin proxy (adds the operator token on the
  server, allow-list) -> coordinator; Zod-validated Axios service, TanStack Query polling; DM-0047 to DM-0049.
