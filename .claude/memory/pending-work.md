# Pending work

## Phase 5 acceptance (blocking the claim "runs real workloads in Docker")

Run `tests/e2e/test_docker_e2e.py` on a machine with Docker (pytest `-m e2e`, with
`NEXORA_TEST_DATABASE_URL` and `NEXORA_TEST_REDIS_URL`) and record the measured container start, pull and
log delay numbers. Until then the SDK client has only been verified against a mocked SDK and the engine
against an in-memory runtime.

## Next prompt

Prompt 7. Not started. Still out of scope: authentication and RBAC, multi-tenancy, Tailscale automation, gRPC,
marketplace, AI agents, billing, notifications, cloud deployment, Kubernetes.

## Phase 6 follow-ups

- Run the dashboard end to end in CI (jobs `dashboard` and `dashboard-e2e` are written, not yet run on a hosted
  runner) and measure the page budgets on a normal workstation (KI-18).
- Firefox and WebKit Playwright projects (KI-20); visual regression.
- Operator login behind the existing proxy (R-16); server-sent events instead of polling (KI-17).
- Generate the Zod schemas from the coordinator's OpenAPI document (R-17).
- Task priority aging or quotas (KI-19); shared scheduler status when the coordinator is scaled out (KI-16).

## Follow-ups

- Hosted CI job for the Docker e2e tests (Linux runner with Docker).
- Per-task network opt-in and registry credentials for private images (DM-0040, DM-0041).
- Image pruning; disk-backed log spill for very long outages (DM-0042).
- Node labels so the scheduler can enforce tags (DM-0037; priority is done, DM-0045).
- Retention rules for `placement_history`, `scheduler_events`.
- Linux and macOS agent runs.

## Open questions requiring a decision record before use

- Metrics storage and visualization (R-06).
- Agent packaging and distribution per OS (R-03).

## Deferred by design

Task cancellation, node drain and removal, cluster summary endpoint, multi-GPU, API versioning, TLS termination.
