# Pending work

## Phase 5 acceptance (blocking the claim "runs real workloads in Docker")

Run `tests/e2e/test_docker_e2e.py` on a machine with Docker (pytest `-m e2e`, with
`NEXORA_TEST_DATABASE_URL` and `NEXORA_TEST_REDIS_URL`) and record the measured container start, pull and
log delay numbers. Until then the SDK client has only been verified against a mocked SDK and the engine
against an in-memory runtime.

## Next prompt

Prompt 6: dashboard, cluster monitoring, real-time operations console. Not started. Out of scope so far:
authentication, multi-tenancy, Tailscale automation, gRPC, marketplace, AI agents.

## Follow-ups

- Hosted CI job for the Docker e2e tests (Linux runner with Docker).
- Per-task network opt-in and registry credentials for private images (DM-0040, DM-0041).
- Image pruning; disk-backed log spill for very long outages (DM-0042).
- Node labels and task priority so the scheduler can enforce tags and priority (DM-0037).
- Retention rules for `placement_history`, `scheduler_events`.
- Linux and macOS agent runs.

## Open questions requiring a decision record before use

- Metrics storage and visualization (R-06).
- Browser-level frontend test tooling.
- Agent packaging and distribution per OS (R-03).
- Dashboard server-side token handling (operator token never reaches the browser).

## Deferred by design

Task cancellation, node drain and removal, cluster summary endpoint, multi-GPU, API versioning, TLS termination.
