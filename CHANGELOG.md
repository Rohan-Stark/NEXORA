# Changelog

All notable changes are recorded here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning: lockstep SemVer (DM-0006). Every merged change updates this file in the same pull request,
under Added, Changed, Removed or Fixed. Write "None." where a section has no entries for a release.

## [0.7.0] - 2026-12-27

### Added

- Connect Invite system for trusted private-network onboarding:
  - Migration `0005_connect_invites.py` adds the `connect_invites` table with status tracking (`pending`,
    `accepted`, `declined`, `revoked`, `expired`) and single-use hashed claim tokens.
  - Coordinator invite API (`POST /invites`, `GET /invites`, `DELETE /invites/{id}`, `GET /invites/devices`,
    `POST /invites/presence`, `GET /invites/pending`, `POST /invites/{code}/respond`) broadcasts LAN invite
    notifications and issues single-use `dmi_` registration tickets without exposing the master join token.
  - Dashboard `/join` portal (`dashboard/src/app/join/page.tsx`, `dashboard/src/views/join-view.tsx`) and
    same-origin `/api/join/[...path]` proxy route so nearby devices can view and accept invites from a browser.
  - Improved LAN discovery (subnet broadcast and fast HTTP fallback), auto-detection of `.venv` Python in
    `scripts/join_nearby.py`, and unit tests in `tests/unit/test_invites.py`.
- CI/CD workflows, container packaging, and dependency automation:
  - `.github/workflows/ci-build-artifacts.yml`: builds and uploads downloadable workflow artifacts for
    `nexora-coordinator` (wheel + sdist), `nexora-agent` (wheel + sdist), the dashboard production build, and
    the static MkDocs site on pull requests and pushes to `main`.
  - `.github/workflows/packages-and-containers.yml`: builds `nexora-coordinator` and `nexora-dashboard`
    container images with Buildx GHA caching and OCI labels; pushes to GHCR on `main` and `v*.*.*` tags
    (build-only on PRs).
  - `.github/workflows/release.yml`: on `v*.*.*` tags, verifies Python and dashboard checks, builds wheels,
    sdists, `nexora-docs-<tag>.tar.gz`, and `SHA256SUMS.txt`, generates release notes from `CHANGELOG.md` and
    git commits, and publishes a GitHub Release.
  - `.github/dependabot.yml`: weekly dependency updates for `pip` (`coordinator`, `agent`, `infra/requirements`),
    `npm` (`dashboard`), `github-actions`, and `docker` (`coordinator`, `dashboard`).
  - Hardened multi-stage `dashboard/Dockerfile` (Node 22 Alpine, non-root `nextjs` user, `/dashboard`
    `HEALTHCHECK`, `next start -p 3000 -H 0.0.0.0`) and `dashboard/.dockerignore`.

- Phase 7 hardening, validation and packaging (no new product features): whole-system end-to-end scenarios under
  `tests/e2e/` (node registration, heartbeat flow, scheduler flow, execution flow, failover flow, dashboard flow,
  multi-node cluster, full workflow) and fault-injection tests (coordinator outage, Redis down, Docker unavailable,
  network blackhole and reset) on a real coordinator, real PostgreSQL and Redis and real agent processes; a shared
  `tests/cluster_support.py`. Decision DM-0050.
- `benchmarks/`: load suites for registration (10 to 500 nodes), heartbeats (100 to 5 000), scheduling (100 to 5 000
  tasks), execution (10, 25, 50 concurrent), dashboard reads and a mixed cluster, an in-process scheduler benchmark,
  and generated reports with charts, bottleneck analysis and recommendations in `benchmarks/reports/`. Decision DM-0051.
- `scripts/dev_cluster.py` starts a whole cluster on one machine (optionally with simulated Windows, Linux GPU and macOS
  nodes) and `dashboard/scripts/capture-screenshots.mjs` captures the documentation screenshots. Decision DM-0053.
- Docs: README rewrite, `docs/security-review.md`, `docs/architecture-review.md`, observability checklist, four runbooks
  (node, coordinator, Redis, Docker), deployment, scheduler and dashboard chapters, the interview package (project
  summary, architecture walkthrough, technical decisions, FAQ), the five-minute demo script and the final report.
- Open-source packaging: LICENSE (MIT), CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, ROADMAP, issue templates.

- Phase 6 operations console (`dashboard/`): Next.js 15, TypeScript, Tailwind, TanStack Query, Recharts. Pages
  `/dashboard`, `/nodes`, `/nodes/[id]`, `/tasks`, `/tasks/[id]`, `/tasks/new`, `/logs`, `/scheduler`, `/health`,
  all fed by the coordinator's real API (no mock data): summary cards, utilisation, capacity, execution trend,
  status distribution and scheduler activity charts, node and task tables with filters, a task submission form,
  live-tailing logs, scheduler history with per-decision explanations, and a health page. A same-origin proxy
  adds the operator token on the server and allows only console operations. Design-system components, error
  boundaries, empty, loading and error states, keyboard and screen-reader support. Decisions DM-0047 to DM-0049.
- Coordinator support for the console: task `priority` (0 to 100; migration `0004`; the scheduler queue is now
  `priority DESC, created_at`), `GET /cluster/summary`, `GET /scheduler/status`, and `task_name` on placement
  history items. Decisions DM-0045, DM-0046.
- Dashboard tests: Vitest and Testing Library unit tests, view-level integration tests against Mock Service
  Worker (coverage above 99 % of lines), and Playwright end-to-end tests against a real coordinator seeded through
  its API, including axe accessibility checks, error-path tests and page-readiness budgets.
- Docs: dashboard design, UI information architecture, observability in the UI, Cluster API.


- Phase 5 execution plane (`agent/execution/`): Docker container execution of assigned tasks with image
  management (allow-list, pull policy, retries), a hardened container policy (read-only root, non-root user,
  dropped capabilities, no network, memory/CPU/process/disk limits), live log capture with reconnect and
  recovery, timeout enforcement, a watchdog and orphan sweeps, guaranteed cleanup, failure classification with
  retry advice, structured results with container metadata, a local result archive and execution metrics.
  Decisions DM-0038 to DM-0044. Migration `0003` stores failure category, container metadata, output bytes and
  the placement association on results.
- Execution tests: `DockerClient` fake with real subprocesses for the daemon-free suites, SDK-argument tests,
  engine, log, cleanup, watchdog and whole-agent tests, integration tests on the real coordinator (full flow,
  large output, coordinator outage), and end-to-end tests for a real Docker daemon (skipped without one).
- Phase 4 scheduler (`coordinator/services/scheduler/`): hard filters (node health, OS, CPU, RAM, GPU, tags,
  overload, container runtime, failover exclusion), weighted scoring (CPU 30, RAM 30, GPU 25, health 10,
  failures 5, configurable, `spread` and `pack`), deterministic selection, stored explanations, a leader-locked
  scheduling loop and a `FailoverManager` that returns tasks from silent or offline nodes to the queue.
  Migration `0002` adds `placement_history` and `scheduler_events`. New endpoints `POST /scheduler/evaluate`,
  `GET /scheduler/explanations/{task_id}`, `GET /scheduler/history` and `GET /scheduler/metrics`.
  Decisions DM-0033 to DM-0037.
- Scheduler tests: unit tests for filters, scoring, placement scenarios, explainability, failover rules and
  configuration; real PostgreSQL/Redis integration tests (GPU, iOS/Mac and backend scenarios, failover,
  history, metrics); a placement benchmark for 10, 50, 100 and 500 nodes.
- Phase 3 agent runtime (`agent/`, package `nexora_agent`): hardware discovery (system, CPU, memory, GPU,
  disk, network, Docker), registration with recovery, heartbeats that double as the task poll (DM-0026),
  local process execution of shell, Python and script commands, structured log streaming with a
  persistent retry queue, an ordered result outbox, a validated runtime state machine with generated
  documentation, JSON local state with an instance lock, JSON logging, runtime metrics and a
  loopback-only health endpoint. Decisions DM-0025 to DM-0032.
- Agent tests: 350 offline unit tests (95 % branch-aware coverage), contract tests against the
  coordinator's schemas, and integration and end-to-end tests for the real coordinator (collected, not
  yet run: they need PostgreSQL and Redis).
- Phase 2 coordinator: twelve authenticated/public HTTP operations, typed DTOs, async repositories,
  transaction-scoped services, Alembic baseline `0001`, Redis heartbeat snapshots, attempt fencing,
  log caps, recovery and retention, JSON access logs and separate liveness/readiness probes.
- Installable Python 3.12 coordinator, optional Compose service, offline verification workflow and
  a hosted PostgreSQL 17/Redis 7 integration and coverage gate. See the coordinator operations guide.
- Phase 1 design: domain model, database design (six tables), state machines, system design, API
  contracts (twelve endpoints), scheduler design, sequence diagrams, test specification, acceptance
  criteria, Phase 1 design summary, design review 0001, and decisions DM-0013 to DM-0022 (Proposed).
- Phase 0 foundation: repository layout, `.claude/` project memory, engineering organization and skills,
  governance (DECISIONS.md DM-0001 to DM-0012), MkDocs documentation site, engineering standards,
  test strategy, observability standards, local infrastructure (PostgreSQL and Redis via Docker Compose),
  CI workflow for documentation and Compose validation, and reference-repository study scripts.


### Changed

- `.github/workflows/foundation.yml` now also runs Mypy on `coordinator/migrations/versions/0005_connect_invites.py`
  and Ruff on `scripts/join_nearby.py` alongside the existing coordinator, agent, dashboard, and Playwright checks.
- The dashboard proxy now refuses cross-site and non-JSON state-changing requests (`UNSUPPORTED_MEDIA_TYPE`,
  `CROSS_SITE_REQUEST`), closing security finding S-01 (DM-0052).
- `last_seen_at` in node responses is now the later of the stored value and the newest live heartbeat, because
  the stored value is only refreshed every `liveness_persist_interval_seconds` (DM-0046).
- The scheduler queue index is `(priority DESC, created_at, id)`; the readiness check expects schema revision
  `0004`.

- The agent runs tasks in Docker by default; `NEXORA_AGENT_EXECUTION_ENGINE=local` selects the old local
  process engine. The coordinator requires a container runtime for placement by default
  (`NEXORA_SCHEDULER_REQUIRE_CONTAINER_RUNTIME=true`, DM-0044).
- Results are written to the agent's state file as soon as they are queued, not only after a failed delivery.
- Agent metrics gained the execution counters and timings; assignments may omit a command (the image default
  runs); the agent reports `oom_killed` and `image_pull_failed` termination reasons.
- Project renamed from DevMesh to Nexora (packages `nexora_coordinator`, `nexora_agent`, `NEXORA_*` settings).
- The container-runtime requirement for placement is now a setting, default off (DM-0034).
- Agent skill rule 2 amended: no inbound control surface; one optional loopback-only read-only health
  endpoint (DM-0027). Root tooling now covers `nexora_agent`; `tests/e2e` joins the pytest paths.
- Unit tests are the default. Tests that create databases require explicit integration selection and
  test service URLs. Scheduler integration accepts placement decisions; it does not choose a node.
- DM-0010 and DM-0012 amended while still Proposed: dispatch mechanism and coordinator module names
  (`registry` and `execution` became `nodes`, `heartbeats`, `tasks`).
- Decisions ledger page moved to `docs/decisions/index.md`.
- MVP scope: node drain and removal and task cancellation deferred; single-NVIDIA-GPU placement added.
- Roadmap, phase plan, testing strategy, coordinator and execution skills and coordinator README aligned
  with the Phase 1 design.

### Removed

None.

### Fixed

- `tests/e2e/test_agent_e2e.py` stopped the agent with a blocking call that froze the in-process coordinator, which
  could make the agent's last heartbeat time out on a slow machine; the stop now runs in a thread.
- The readiness check hard-coded schema revision `0002` and so reported the coordinator unready once migration
  `0003` was applied; it now uses a `SCHEMA_REVISION` constant that a unit test compares with the Alembic head.

