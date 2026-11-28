# Pending work

## Next prompt

Prompt 5: Docker execution plane (a second `ExecutionEngine`, resource limits enforced, then turn on
`NEXORA_SCHEDULER_REQUIRE_CONTAINER_RUNTIME` by default per DM-0034). Not started. Out of scope so far: log
streaming changes, dashboard, Tailscale, gRPC, marketplace, AI scheduling.

## Scheduler follow-ups

- Node labels (tags) and a task priority column so `TagFilter` and priority can be enforced (DM-0037).
- Retention rule for `placement_history` and `scheduler_events` (they cascade with tasks today).
- Hosted CI run of the integration and benchmark jobs; Linux and macOS agent runs (KI-06).
- Operator-triggered reschedule endpoint (the service method exists, no HTTP route).

## Later (see `docs/product/roadmap.md`)

Logs and observability, dashboard (information architecture first), hardening and release.

## Open questions requiring a decision record before use

- Metrics storage and visualization (R-06).
- Browser-level frontend test tooling.
- Agent packaging and distribution per OS (R-03).
- Dashboard server-side token handling (operator token never reaches the browser).

## Deferred by design

Task cancellation, node drain and removal, cluster summary endpoint, multi-GPU, API versioning, TLS termination.
