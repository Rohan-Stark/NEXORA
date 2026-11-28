# Changelog

All notable changes are recorded here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning: lockstep SemVer (DM-0006). Every merged change updates this file in the same pull request,
under Added, Changed, Removed or Fixed. Write "None." where a section has no entries for a release.

## [Unreleased]

### Added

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

None.
