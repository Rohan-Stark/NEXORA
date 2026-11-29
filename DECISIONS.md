# Decisions

Canonical ledger of architecture and governance decisions. Append-only: a decision is never edited
after acceptance; it is superseded by a new record that references it.

Required fields per record: Decision ID, Date, Problem, Alternatives, Decision, Tradeoffs, Future Impact.
Status values: `Proposed`, `Accepted`, `Superseded by DM-NNNN`, `Rejected`.
Process and template: `docs/adr/README.md`.

| ID | Title | Status |
|----|-------|--------|
| DM-0001 | Record decisions in an append-only ledger | Accepted |
| DM-0002 | Frozen monorepo layout | Accepted |
| DM-0003 | Locked technology stack | Accepted |
| DM-0004 | Architecture approval gates | Accepted |
| DM-0005 | Trunk-based branching with Conventional Commits | Accepted |
| DM-0006 | Lockstep SemVer releases and Keep a Changelog | Accepted |
| DM-0007 | Test strategy without mocked infrastructure | Accepted |
| DM-0008 | Local infrastructure via Docker Compose, Tailscale at host level | Accepted |
| DM-0009 | `.claude/` project memory and virtual engineering organization | Accepted |
| DM-0010 | Agent-initiated connectivity | Proposed |
| DM-0011 | PostgreSQL is the source of truth, Redis is disposable | Proposed |
| DM-0012 | Modular-monolith coordinator | Proposed |
| DM-0013 | Agent protocol: HTTP request-response with dispatch on heartbeat responses | Proposed |
| DM-0014 | Identity, authentication and ownership scope | Proposed |
| DM-0015 | Node state machine: online, busy, offline | Proposed |
| DM-0016 | Task state machine and delivery semantics | Proposed |
| DM-0017 | Liveness and heartbeat persistence | Proposed |
| DM-0018 | Database conventions and the `task_events` table | Proposed |
| DM-0019 | Scheduler: filter, score, select with reserved-resource accounting | Proposed |
| DM-0020 | Logs in PostgreSQL with caps and retention | Proposed |
| DM-0021 | API conventions and two added agent endpoints | Proposed |
| DM-0022 | Coordinator module and service mapping, shared unit of work | Proposed |
| DM-0023 | Coordinator package, schema deployment and service boundary | Accepted |
| DM-0024 | Separate offline verification from real-service acceptance | Accepted |
| DM-0025 | Agent package, asyncio runtime and dependency wiring | Accepted |
| DM-0026 | Task polling is the heartbeat exchange | Proposed |
| DM-0027 | Loopback-only read-only agent health endpoint | Proposed |
| DM-0028 | Agent local state: JSON file, no stored node token, instance lock | Proposed |
| DM-0029 | Ordered delivery outbox, retry policy and failure recovery | Proposed |
| DM-0030 | Local process execution rules | Proposed |
| DM-0031 | Collector strategy: probes degrade to a status, never to a crash | Proposed |
| DM-0032 | Agent test strategy: fault injection offline, real coordinator for protocol | Accepted |

Prompt 2 authorized implementation of the coordinator against DM-0010 to DM-0022. This does not
authorize building the scheduler algorithm, an agent or a dashboard, or constitute release sign-off.
Prompt 3 authorized the agent runtime against DM-0010, DM-0013, DM-0014 and DM-0016 with local process
execution only (DM-0025 to DM-0032). It does not authorize Docker execution, scheduling or a dashboard.

---

## DM-0001 — Record decisions in an append-only ledger

- **Date:** 2026-11-27
- **Status:** Accepted
- **Problem:** Distributed-systems work produces many cross-cutting choices. Without a durable record,
  rationale is lost and decisions are silently reversed.
- **Alternatives:** (a) One file per ADR under `docs/adr/`; (b) wiki or issue tracker; (c) single ledger file.
- **Decision:** A single root ledger (`DECISIONS.md`) holds every record. `docs/adr/` holds the process and
  template only; the MkDocs site embeds this file.
- **Tradeoffs:** A single file grows long and merge conflicts are possible. Gains: one place to read,
  grep, and review; no drift between index and bodies.
- **Future Impact:** If the file exceeds roughly 1500 lines, split by year into `docs/adr/` and keep this
  file as the index. That split requires a new record.

## DM-0002 — Frozen monorepo layout

- **Date:** 2026-11-27
- **Status:** Accepted
- **Problem:** Components (coordinator, agent, dashboard, shared) evolve together while contracts are
  unstable. The layout must be fixed so every agent and contributor knows where work belongs.
- **Alternatives:** Polyrepo per component; monorepo with free-form layout; monorepo with fixed layout.
- **Decision:** One repository with the top-level directories `.claude/ docs/ coordinator/ agent/ dashboard/
  shared/ infra/ tests/ benchmarks/ sample-tasks/ future/`. Root tooling files are allowed only when a tool
  requires them at the root: `mkdocs.yml`, `pyproject.toml`, `.gitignore`, `.gitattributes`, `.editorconfig`,
  `.github/`. Python import packages are `nexora_coordinator`, `nexora_agent`, `nexora_shared`, located at
  `<component>/src/<package>/`. Changing the layout requires a superseding decision.
- **Tradeoffs:** Atomic cross-component changes and a single CI, at the cost of coarser access control and
  a CI that must scope work by path as the repo grows.
- **Future Impact:** `future/` is documentation-only until an item is promoted by an accepted decision.
  Extracting a component into its own repository later is possible because components share code only
  through `shared/`.

## DM-0003 — Locked technology stack

- **Date:** 2026-11-27
- **Status:** Accepted
- **Problem:** Technology churn is the largest avoidable risk for a project built by agents across many
  sessions. The stack must be fixed and each choice justified.
- **Alternatives:** Go for coordinator and agent; gRPC-only control plane; Prometheus plus Grafana for
  monitoring; Vite SPA for the dashboard.
- **Decision:** Backend Python 3.12+, FastAPI, SQLAlchemy, Alembic, PostgreSQL, Redis, structlog. Frontend
  Next.js 15, TypeScript, Tailwind, shadcn/ui, TanStack Query, Recharts. Agent Python, psutil, docker SDK.
  Infrastructure Docker, Docker Compose, Tailscale. Docs MkDocs Material. Tests pytest, pytest-asyncio,
  pytest-cov.
  - Python everywhere: one language across coordinator and agent; `psutil` and the Docker SDK give
    Windows, Linux and macOS coverage with one code path.
  - PostgreSQL: relational integrity and transactional scheduling state. Alembic: versioned migrations.
  - Redis: low-latency liveness and fan-out where durability is not needed.
  - Tailscale: encrypted overlay across NAT without building a relay.
  - Adding any dependency outside this list requires a superseding decision.
- **Tradeoffs:** Python limits agent footprint and raw performance compared with Go or Rust; distribution
  to nodes needs a Python runtime or a packaged build.
- **Future Impact:** Open questions deliberately not decided here: metrics storage and dashboards,
  browser-level frontend test tooling, agent packaging. Each needs a record before introduction.

## DM-0004 — Architecture approval gates

- **Date:** 2026-11-27
- **Status:** Accepted
- **Problem:** The brief requires architecture, documentation and tests before code, and no implementation
  without approved architecture.
- **Alternatives:** Informal review; gate per phase only; gate per feature.
- **Decision:** Gates G0 to G4 defined in `docs/engineering/development-workflow.md`. A feature may not enter
  implementation (G2) until its design is accepted (G1), recorded in DECISIONS.md where it changes
  architecture, and its acceptance tests are written (G2 precondition).
- **Tradeoffs:** Slower start for each feature; prevents rework from unreviewed designs.
- **Future Impact:** The gate list is the contract between the orchestrator and every specialist role.

## DM-0005 — Trunk-based branching with Conventional Commits

- **Date:** 2026-11-27
- **Status:** Accepted
- **Problem:** Need a branching model that stays simple for a small team and AI agents while keeping `main`
  releasable.
- **Alternatives:** GitFlow (develop/release/hotfix); GitHub Flow with long-lived feature branches;
  trunk-based with short-lived branches.
- **Decision:** `main` is always releasable. Work happens on short-lived branches
  (`feat/`, `fix/`, `docs/`, `chore/`, `refactor/`, `test/`) merged by pull request with squash. Commit
  and PR titles follow Conventional Commits. Releases are tags on `main`.
- **Tradeoffs:** Incomplete features must be merged behind design discipline (small increments) rather than
  parked on long branches. No `develop` buffer.
- **Future Impact:** Release branches are introduced only if a supported older minor version needs a patch;
  that requires a new record.

## DM-0006 — Lockstep SemVer releases and Keep a Changelog

- **Date:** 2026-11-27
- **Status:** Accepted
- **Problem:** Coordinator, agent and dashboard share contracts; independent versioning would create a
  compatibility matrix before there is a stable contract.
- **Alternatives:** Per-component versions; calendar versioning; lockstep SemVer.
- **Decision:** One SemVer version for the whole repository, `0.y.z` until the public contracts are
  declared stable. `CHANGELOG.md` follows Keep a Changelog with sections Added, Changed, Removed, Fixed.
- **Tradeoffs:** Agent and coordinator are released together even when only one changed.
- **Future Impact:** Wire-protocol compatibility policy between agent and coordinator versions is defined
  in Prompt 1 (service contracts).

## DM-0007 — Test strategy without mocked infrastructure

- **Date:** 2026-11-27
- **Status:** Accepted
- **Problem:** The brief forbids mock data and fake APIs, yet unit tests need isolation.
- **Alternatives:** Heavy mocking; in-memory fakes of PostgreSQL/Redis (for example SQLite); real
  services from Compose.
- **Decision:** Integration and end-to-end tests run against real PostgreSQL, Redis and Docker. Unit tests
  cover pure logic only (for example placement scoring) and take plain inputs, not mocked collaborators.
  SQLite is not used as a stand-in for PostgreSQL. Details in `docs/testing/strategy.md`.
- **Tradeoffs:** Integration tests need Docker and are slower. Gains: tests that fail for real reasons.
- **Future Impact:** CI must provide Docker. Coverage gate is 85 percent line and branch for
  coordinator and agent, 90 percent for shared.

## DM-0008 — Local infrastructure via Docker Compose, Tailscale at host level

- **Date:** 2026-11-27
- **Status:** Accepted
- **Problem:** Developers need a one-command backing-service environment; nodes on different networks need
  connectivity.
- **Alternatives:** Install services natively; Kubernetes (kind/minikube); Tailscale as a Compose sidecar.
- **Decision:** `docker-compose.yml` provides PostgreSQL and Redis in Phase 0, bound to `127.0.0.1`, secrets
  from `.env`, no default passwords. Application services join Compose in the phase that creates them.
  Tailscale is installed on each host, not containerized, so agents and the coordinator are reachable
  by tailnet addresses.
- **Tradeoffs:** Host-level Tailscale is a manual prerequisite for multi-device setups.
- **Future Impact:** Compose is a development and single-host deployment tool; production-grade
  deployment is out of scope until a record says otherwise.

## DM-0009 — `.claude/` project memory and virtual engineering organization

- **Date:** 2026-11-27
- **Status:** Accepted
- **Problem:** AI agents lose context between sessions; role boundaries blur without a written contract.
- **Alternatives:** Rely on chat history; keep notes outside the repo; keep memory in the repo.
- **Decision:** `.claude/` is the versioned project memory. Every prompt must read `memory/` at start and
  update it at end. Nine specialist roles plus a central orchestrator are defined in
  `docs/organization/engineering-organization.md`; skills in `.claude/skills/` encode per-domain rules.
- **Tradeoffs:** Memory files must be kept accurate or they mislead; update is part of the definition of done.
- **Future Impact:** Memory content is reviewed in pull requests like code.

## DM-0010 — Agent-initiated connectivity

- **Date:** 2026-11-27
- **Status:** Proposed (ratified at the Phase 1 design review; connection model refined by DM-0013)
- **Problem:** Nodes are laptops and desktops behind NAT, firewalls, and changing addresses. The coordinator
  cannot assume inbound reachability to nodes.
- **Alternatives:** Coordinator connects to each node; bidirectional connectivity; node-initiated
  connections only.
- **Decision:** Every agent opens outbound connections to the coordinator; the coordinator never dials an
  agent. Work, cancellation and control signals reach agents on connections the agent opened.
- **Tradeoffs:** Latency of command delivery is bounded by how often the agent contacts the coordinator
  (DM-0013 fixes the mechanism and the 5 s default).
- **Future Impact:** Mirrors the client-to-server model of Nomad clients, Kubernetes kubelets and Temporal
  workers. Constrains the service-contract design.

## DM-0011 — PostgreSQL is the source of truth, Redis is disposable

- **Date:** 2026-11-27
- **Status:** Proposed (ratified at the Phase 1 design review)
- **Problem:** Two data stores invite ambiguity about which one is authoritative after a crash.
- **Alternatives:** Redis as primary for hot state; PostgreSQL only; PostgreSQL authoritative with Redis
  as a rebuildable acceleration layer.
- **Decision:** All state whose loss would change cluster outcomes (nodes, tasks, placements, execution
  records) lives in PostgreSQL. Redis holds only data that can be rebuilt or is safely lost (liveness
  signals, short-lived fan-out). Flushing Redis must never lose a task.
- **Tradeoffs:** Some writes go to PostgreSQL that a cache-first design would avoid.
- **Future Impact:** Recovery after coordinator restart is a PostgreSQL read plus re-learning liveness from
  agents.

## DM-0012 — Modular-monolith coordinator

- **Date:** 2026-11-27
- **Status:** Proposed (ratified at the Phase 1 design review)
- **Problem:** Registry, scheduler, API and log ingestion could be separate services; doing so now adds
  network hops and operational cost before load or team size justify it.
- **Alternatives:** Microservices from day one; one undifferentiated service; modular monolith with
  enforced internal boundaries.
- **Decision:** The coordinator is one deployable with internal modules (API, nodes, heartbeats, tasks,
  scheduler, logs) that communicate only through module interfaces, never through each
  other's database tables. Module names amended in Phase 1 from the first draft (`registry`, `execution`)
  to match the services; see DM-0022.
- **Tradeoffs:** One process scales as a unit; a heavy module can affect others.
- **Future Impact:** The scheduler is the first candidate for extraction because it is a pure decision
  function over cluster state; boundary rules are in `docs/architecture/service-boundaries.md`.

## DM-0013 — Agent protocol: HTTP request-response with dispatch on heartbeat responses

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** DM-0010 forbids the coordinator from dialing agents, so the mechanism that delivers work and
  stop orders to an agent must be chosen.
- **Alternatives:** (a) Long-poll endpoint per agent; (b) persistent WebSocket or gRPC stream;
  (c) plain periodic HTTP where the heartbeat response carries assignments and stop orders.
- **Decision:** Option (c). The agent calls `POST /nodes/heartbeat` every 5 s (+/-10 % jitter); the response
  carries unacknowledged `assignments` and `stop_tasks`. Progress is reported by separate agent requests
  (`started`, `result`, `logs`). No endpoint exists for the coordinator to push to agents.
- **Tradeoffs:** Dispatch latency up to 5 s; every heartbeat carries a small reconciliation cost.
  Gains: stateless coordinator, trivial through NAT, proxies and Tailscale, no connection lifecycle to
  fail, one code path for liveness and delivery.
- **Future Impact:** If sub-second dispatch becomes a requirement, add long-poll on the same endpoint
  without changing the contract shape. Task cancellation would reuse `stop_tasks`.

## DM-0014 — Identity, authentication and ownership scope

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** R-02: nodes must not join or be impersonated without authorization, operators need access
  control, and multi-tenancy must not be precluded (`future/multi-tenancy.md`).
- **Alternatives:** Mutual TLS; one shared token for everything; Tailscale identity only; join token for
  enrollment plus per-node tokens plus an operator token.
- **Decision:** A configured **join token** authorizes registration only. Registration returns a per-node
  **node token** (32 random bytes, stored as SHA-256). A configured **operator token** authorizes operator
  endpoints. Nodes are identified by an agent-reported `machine_id`; registering again with the same
  `machine_id` returns the same node with a rotated token. Every request resolves to an `owner_scope`
  (`default`), carried as a column on `nodes` and `tasks`; child tables inherit it.
- **Tradeoffs:** The join token can claim any `machine_id`; this is acceptable because holding it already
  grants enrollment. A single static operator token has no per-user identity or audit trail.
- **Future Impact:** Users, roles and per-scope tokens replace the operator token without changing the
  endpoint set. Join tokens can become expiring and single-use.

## DM-0015 — Node state machine: online, busy, offline

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** The brief's example lifecycle was `REGISTERING`, `ONLINE`, `BUSY`, `OFFLINE`; the meaning of
  each had to be fixed.
- **Alternatives:** Keep `REGISTERING`; add `DRAINING`, `UNHEALTHY`; derive `busy` at read time.
- **Decision:** Three persisted states. `REGISTERING` is dropped because registration is atomic and has no
  approval step. `busy` means at least one task is `assigned` or `running` on the node, maintained in the same
  transaction as the task transition; busy nodes remain schedulable while capacity remains. Docker being
  unavailable is a condition, not a state.
- **Tradeoffs:** `busy` is derived data that must be kept consistent (tested as an invariant). Gain: the
  state is visible in a single column for the dashboard and queries.
- **Future Impact:** `draining` can be added with a drain endpoint; the transition table extends additively.

## DM-0016 — Task state machine and delivery semantics

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** Tasks run on unreliable devices; the system must define what happens on loss, retry and
  duplicate reports without ambiguity.
- **Alternatives:** Always retry on loss (at-least-once); never retry (at-most-once); per-task policy.
  Include cancellation now or defer.
- **Decision:** Six states (`created`, `queued`, `assigned`, `running`, `success`, `failed`).
  `attempt` increments on every assignment and acts as a fencing token; `run_count` counts runs that
  started and is bounded by `max_attempts` (default 1, maximum 5). A task lost while `running` fails with
  `lost` when no budget remains (at-most-once default) and is requeued otherwise (at-least-once by opt-in).
  A task lost while only `assigned` is requeued without consuming budget. Reports for stale attempts are
  rejected and the stale container is stopped. Cancellation is deferred; it is outside the MVP list.
- **Tradeoffs:** Users who want automatic recovery must opt in and make tasks idempotent. A task that fails
  because of its own error is never retried.
- **Future Impact:** `cancelled` and `cancelling` states, priorities and dependency states extend the table.

## DM-0017 — Liveness and heartbeat persistence

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** Heartbeats are the highest-rate write in the system and must not make PostgreSQL the
  bottleneck, yet liveness must survive a Redis flush (DM-0011).
- **Alternatives:** Persist every heartbeat to PostgreSQL; Redis only; Redis for hot state with throttled
  PostgreSQL persistence and a dual-source offline rule.
- **Decision:** Every heartbeat updates a Redis hash with a TTL. A `heartbeats` row and `nodes.last_seen_at`
  are written at most every 30 s, and immediately when node state or `docker_available` changes. A node is
  `offline` only when its Redis key is absent and `last_seen_at` is older than 45 s. Parameters: interval 5 s,
  persist 30 s, offline after 45 s, loss grace 120 s; startup validation enforces
  `offline_after > persist + interval`. Decisions use the coordinator clock.
- **Tradeoffs:** Persisted metrics have 30 s resolution; offline detection takes up to 50 s; two sources of
  liveness are more complex than one.
- **Future Impact:** If node counts grow, raise the persist interval or partition `heartbeats` by time.

## DM-0018 — Database conventions and the `task_events` table

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** The five required tables need consistent conventions and cannot by themselves hold state
  history, placement reasons or idempotency data.
- **Alternatives:** PostgreSQL `ENUM` types vs `text` with `CHECK`; one JSONB `required_resources` column
  vs typed columns; no history table vs `task_events`; unit-less vs unit-suffixed names.
- **Decision:** `text` plus `CHECK` for enumerations; typed `req_*` columns for resources (summable and
  constrainable), exposed as one `required_resources` object in the API; unit suffixes (`_mib`, `_seconds`,
  `_percent`) and `_at` timestamps, so brief names `ram_total`, `duration`, `last_seen`, `*_usage`,
  `timestamp` map to `ram_total_mib`, `duration_seconds`, `last_seen_at`, `*_usage_percent`, `recorded_at`
  or `logged_at`; UUID keys for API entities and `bigint` identity keys for high-volume tables; `task_events`
  as a sixth table; `owner_scope` on `nodes` and `tasks`; added columns (`image`, `machine_id`, `arch`,
  `docker_available`, `attempt`, `run_count`, `seq`, `stream`, `termination_reason` and others) listed in
  the domain model with their reasons.
- **Tradeoffs:** More columns than the brief lists; adding an enum value requires a constraint
  migration. Gain: integrity enforced by the database and no hidden units.
- **Future Impact:** Time partitioning of `heartbeats`, `task_logs` and `task_events` is possible later
  because their primary keys are surrogate identities.

## DM-0019 — Scheduler: filter, score, select with reserved-resource accounting

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** Choose how tasks are matched to nodes and what is guaranteed.
- **Alternatives:** Match on measured utilization; first-fit; random; two-phase filter and score with
  reservations; external scheduler library.
- **Decision:** A pure placement engine runs filter, score (spread by default, pack optional, GPU-waste
  penalty), select (deterministic tie-breaks), inside a leader-elected scheduler loop (PostgreSQL advisory
  lock). Capacity is `allocatable_fraction` (0.9) of CPU and memory minus **reserved** amounts from
  active tasks; measured usage only excludes overloaded nodes (>= 95 %) and breaks ties. Commit
  re-validates under a node row lock with compare-and-set. FIFO with no head-of-line blocking. GPU is
  one exclusive unit per node and `gpu_present` is true only for NVIDIA GPUs the Docker runtime can
  use (detected by the agent through `nvidia-smi`; Metal and others report false in the MVP).
- **Tradeoffs:** Reservations ignore non-Nexora load on a user's machine, mitigated only by the overload
  filter. One GPU unit under-describes multi-GPU hosts.
- **Future Impact:** Expansion path in `docs/architecture/scheduler-design.md`; engine interface stays stable.

## DM-0020 — Logs in PostgreSQL with caps and retention

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** Phase 0 left log storage open (`docs/architecture/service-boundaries.md`).
- **Alternatives:** Object storage or files; a dedicated log store; PostgreSQL table with limits.
- **Decision:** PostgreSQL `task_logs`, unique on (`task_id`, `attempt`, `seq`) for idempotent ingestion,
  with per-task caps (20 000 entries, 10 MiB), 8 KiB message limit, 14-day retention. Other retention:
  heartbeats 7 days, terminal tasks 90 days. All configurable.
- **Tradeoffs:** Not suitable for high-volume logging; a noisy task is truncated. Gain: no new
  infrastructure and transactional consistency with task state.
- **Future Impact:** `output_location` is a URI so artifacts and full logs can later live elsewhere.

## DM-0021 — API conventions and two added agent endpoints

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** The brief lists ten endpoints; with DM-0010 the agent still needs a way to report start and
  completion, and cross-cutting conventions must be fixed.
- **Alternatives:** Reuse the log endpoint for status; fold status into heartbeats; add two endpoints.
  Versioned path prefix vs none.
- **Decision:** Keep the ten paths exactly; add `POST /tasks/{id}/started` and `POST /tasks/{id}/result`.
  No path version before 1.0 (lockstep releases, DM-0006). Error envelope with stable codes; keyset
  pagination; `Idempotency-Key` on `POST /tasks`; `X-Correlation-Id`; strict request validation;
  lowercase enumerations; `GET /health` with `ready` and `live` probes.
- **Tradeoffs:** Two endpoints beyond the brief; no versioning safety net until 1.0.
- **Future Impact:** Cancel, drain and cluster summary endpoints are deferred with documented extension points.

## DM-0022 — Coordinator module and service mapping, shared unit of work

- **Date:** 2026-11-27
- **Status:** Proposed
- **Problem:** Phase 0 named coordinator modules `registry` and `execution`; the Phase 1 brief names five
  services. Cross-service transitions (task assignment also changes node status) must stay atomic.
- **Alternatives:** Keep Phase 0 names and map many-to-one; rename modules to match services; collapse
  services into fewer modules.
- **Decision:** Modules are `api`, `nodes` (Node Service), `heartbeats` (Heartbeat Service), `tasks`
  (Task Service), `scheduler` (Scheduler Service), `logs` (Log Service). Services call each other only
  through interfaces. A single transaction (unit of work) is passed across interfaces when one state
  change spans two modules, which is why modules share the process and database (DM-0012). The scheduler
  loop owns database access; its placement engine owns none.
- **Tradeoffs:** The unit-of-work parameter couples module interfaces to a transaction handle.
- **Future Impact:** Extracting a module into a process requires replacing shared transactions with an
  explicit protocol (saga or compare-and-set with reconciliation); this is the main cost of extraction.

## DM-0023: Coordinator package, schema deployment and service boundary

- **Date / status:** 2026-11-28 / Accepted for the coordinator in Prompt 2.
- **Problem:** The requested physical layout differs from DM-0002's provisional component `src` layout;
  workers must share transactions without coupling HTTP routes to SQL or implementing scheduling.
- **Alternatives:** Duplicate import trees; expose placement as a public write endpoint; migrate on every worker boot.
- **Decision:** Map the `coordinator/` directory to the `nexora_coordinator` Python package. DTOs belong
  to its `schemas/` for now; consumers use OpenAPI. Keep routing, services, repositories and unit of work
  separate. The placement port is internal and has no scoring implementation. Lock node before task on
  transitions that affect reservations. Commit durable changes before publishing Redis snapshots.
  Deploy the six-table Alembic revision separately; require that revision at readiness. Use the specified
  SHA-256 digest for random node tokens and `SECRET_KEY` for cursor signatures, not bearer-token storage.
- **Tradeoffs:** A schema upgrade is an explicit deployment step. A lost cache publication may delay
  monitoring but cannot roll back a task. Changing the signing key invalidates outstanding cursors.
- **Future impact:** Prompt 3 consumes the wire contracts, not coordinator internals. A future scheduler
  can commit placements without changing the public routes. Other components retain DM-0002's layout.

## DM-0024: Separate offline verification from real-service acceptance

- **Date / status:** 2026-11-28 / Accepted.
- **Problem:** The current development device is not configured for service-backed verification.
- **Alternatives:** Require a local stack for every test; substitute SQLite or a fake Redis; split test jobs.
- **Decision:** In `tests/unit/` exercise real validation, state rules, middleware and OpenAPI without
  service connections. Render migrations with `--sql`. Opt in to `tests/integration/` with dedicated
  service URLs. Hosted CI supplies PostgreSQL 17 and Redis 7 and enforces 85% branch-aware coverage
  over both suites. Unprefixed deployment settings are aliases; project-prefixed names take precedence.
- **Tradeoffs:** The default suite does not prove persistence, live boot, or readiness against services.
  A collected integration test or configured CI job is not a pass.
- **Future impact:** Keep runtime acceptance open until the combined gate runs on a provisioned test
  environment. No agent, scheduler loop, Docker task execution or overlay networking is part of this phase.

## DM-0025: Agent package, asyncio runtime and dependency wiring

- **Date / status:** 2026-11-28 / Accepted for the agent in Prompt 3.
- **Problem:** DM-0002 placed the agent at `agent/src/nexora_agent/`; Prompt 3 requires a flat `agent/`
  layout with `app/`, `collectors/`, `communication/`, `heartbeat/`, `runtime/`, `execution/`, `logging/`,
  `config/`, `state/`, `services/` and `exceptions/`. The agent runs HTTP calls, child processes, log
  streaming and timers together on machines that may be laptops.
- **Alternatives:** A thread per concern with queues; `requests` plus threads; a `src/` layout beside the
  requested one; one asyncio event loop with `httpx.AsyncClient`.
- **Decision:** Map the `agent/` directory to the `nexora_agent` package, as DM-0023 did for the
  coordinator, installed with `pip install ./agent` (entry point `nexora-agent`, or
  `python -m nexora_agent`). Run everything on one asyncio loop: HTTP with `httpx`, child processes with
  `asyncio.create_subprocess_*`, blocking probes (`psutil`, `nvidia-smi`, the Docker SDK) in worker
  threads. Collaborators are constructor-injected and wired in one place, `app/container.py`; the
  runtime state is a validated state machine. The agent reads coordinator contracts from its own models in
  `communication/models.py` and never imports coordinator code.
- **Tradeoffs:** The package directory `logging/` shares a name with the standard library, which is safe
  only because every import is absolute; the agent must never be started with `agent/` on `sys.path`
  (use `python -m nexora_agent`). Windows needs the Proactor loop (the default) for subprocesses.
- **Future impact:** A Docker engine is a second `ExecutionEngine` implementation behind the same interface.

## DM-0026: Task polling is the heartbeat exchange

- **Date / status:** 2026-11-28 / Proposed.
- **Problem:** Prompt 3 lists a polling service and "Poll Tasks", but DM-0013 and the coordinator have no
  task-poll endpoint: assignments and stop orders are returned by `POST /nodes/heartbeat`.
- **Alternatives:** Add a poll endpoint; call the heartbeat endpoint twice per cycle; treat the heartbeat
  response as the poll.
- **Decision:** `HeartbeatService` owns the periodic exchange (`HEARTBEAT_INTERVAL`, +/-10 % jitter; at
  most a third of the coordinator's offline window). `TaskPollingService` is the listener that validates
  each assignment, converts it to a `TaskSpec` and dispatches it to the runtime, handling stop orders
  first. `poll_now()` triggers an early exchange, which the runtime uses when a task ends. Assignments
  repeat until `started` is acknowledged, so the runtime de-duplicates by (task id, attempt). An
  assignment that fails validation (for example no `command`) is answered with a `start_failed` result.
- **Tradeoffs:** There is no separate polling interval; the heartbeat interval is the dispatch latency.
- **Future impact:** Long-poll on the same endpoint (DM-0013) changes only the heartbeat loop.

## DM-0027: Loopback-only read-only agent health endpoint

- **Date / status:** 2026-11-28 / Proposed. Amends rule 2 of the agent skill ("no listening port").
- **Problem:** Prompt 3 requires an internal runtime health endpoint, while DM-0010 forbids anything the
  coordinator could use to dial an agent.
- **Alternatives:** No endpoint (log and file only); an endpoint on all interfaces; a loopback endpoint.
- **Decision:** A small asyncio HTTP server bound to `127.0.0.1` (configuration rejects any non-loopback
  host) serves `GET /health` (200 while the node is operating, 503 otherwise) and `GET /metrics` (the
  counters). It accepts no other method and carries no control operations. It can be disabled
  (`HEALTH_ENABLED=false`).
- **Tradeoffs:** Reachable by other local users. It exposes only state and counters, never secrets.
- **Future impact:** Prometheus text exposition is a later decision (observability standards).

## DM-0028: Agent local state: JSON file, no stored node token, instance lock

- **Date / status:** 2026-11-28 / Proposed.
- **Problem:** The agent must survive restarts (identity, undelivered reports, leftover processes) without
  becoming an authority (agent skill, rule 5) or storing secrets in a place that is easy to leak.
- **Alternatives:** SQLite; a JSON file with the node token; a JSON file without it.
- **Decision:** One JSON file `state.json` (schema version 1) in the state directory, written atomically
  (temporary file, flush, `fsync`, replace) and owner-readable on POSIX. It holds the node id and
  registration info, the last runtime state, child process records (pid and creation time), undelivered
  `started`/`result` reports and undelivered log batches. The node token is never persisted: every start
  registers again with the join token (DM-0014 makes registration idempotent and rotates the token). A lock
  file with the owner's pid and creation time allows one agent per state directory and is taken over when
  its owner is dead. A corrupt state file is moved aside and ignored; a newer schema stops the agent.
- **Tradeoffs:** A start needs the join token even when a node token existed. State is lost if the
  directory is lost, which only costs undelivered reports.
- **Future impact:** Moving to SQLite changes `state/local_store.py` only.

## DM-0029: Ordered delivery outbox, retry policy and failure recovery

- **Date / status:** 2026-11-28 / Proposed.
- **Problem:** Results and logs must reach a coordinator that may be down for minutes, restarted, or
  reject a request for good (DM-0016 fencing), and the agent must not hammer it or lose output.
- **Alternatives:** Fail the task when delivery fails; unbounded in-memory queues; a bounded durable
  outbox with classified errors.
- **Decision:** One `RetryPolicy` (exponential backoff, jitter that only shortens delays, maximum delay,
  maximum attempts or unbounded) is applied per operation: registration retries without limit and
  distinguishes a rejected join token (fatal, state ERROR) from an unavailable coordinator (state OFFLINE,
  retry); heartbeats retry a few times inside one interval, then the next heartbeat is the retry; `started`
  and `result` go through a FIFO outbox (started before result) that retries with backoff, is persisted as
  soon as a delivery fails and is restored at start; log batches are retried per task, in order, and the
  coordinator's `(attempt, seq)` idempotence makes resending safe. Errors are classified: transient
  (connection, timeout, 408/425/429/5xx) are retried; `401` triggers re-registration and keeps the data;
  any other refusal (including `409` for a fenced attempt and `413` for an oversized batch, which is
  split first) drops the item and counts it. Unfinished tasks at shutdown are killed and not reported, so
  the coordinator's loss rules decide the outcome (DM-0016). The agent becomes OFFLINE after
  `OFFLINE_AFTER_FAILED_HEARTBEATS` failed cycles and returns to ONLINE on the first success.
- **Tradeoffs:** Pending log entries are capped (default 50 000) and the oldest are dropped beyond it, so a
  very long outage can lose logs; the loss is counted and logged. A result for a task the coordinator has
  already failed is dropped.
- **Future impact:** Cancellation reuses `stop_tasks`; an `oom_killed` or `image_pull_failed` reason joins
  the result classification with the Docker engine.

## DM-0030: Local process execution rules

- **Date / status:** 2026-11-28 / Proposed.
- **Problem:** Prompt 3 executes shell commands, Python commands and simple scripts as local processes,
  while the task contract carries a Docker `image` and a `command` list (null means the image default).
- **Alternatives:** Always run through a shell; always run argument vectors; classify by shape.
- **Decision:** `image` is recorded but ignored. A missing `command` is a validation failure. A one-item
  command is a shell command line (`/bin/sh -c` or `cmd.exe /c`); a longer command is an argument vector
  run without a shell. `python`, `python3` and `py` run with the agent's interpreter; `.py`, `.sh`, `.ps1`,
  `.bat` and `.cmd` files run with their interpreter where the platform has one. Children get the host
  environment minus names that look like secrets or start with `NEXORA_`, plus the task's variables
  (never filtered) and `NEXORA_TASK_ID` and `NEXORA_ATTEMPT`. Each task runs in a fresh working
  directory that is removed afterwards. Output is read from the first byte, split into lines (long lines
  chunked at 8 KiB), streamed to the log streamer and captured (tail, 64 KiB per stream by default). A
  timeout or stop order terminates the whole process tree, then kills survivors after a grace period.
  Windows' unsigned exit codes are reported as signed 32-bit values. Failure to start reports
  `start_failed`; a timeout reports `timeout` without an exit code; resource requests are not enforced.
- **Tradeoffs:** A shell line is only as safe as the operator who submits it; tasks are executed with the
  agent's privileges. CPU and memory limits do not exist until containers do.
- **Future impact:** The Docker engine enforces `required_resources`; the classification rules end there.

## DM-0031: Collector strategy: probes degrade to a status, never to a crash

- **Date / status:** 2026-11-28 / Proposed.
- **Problem:** Discovery runs on arbitrary hardware and permissions: no GPU, an unsupported GPU, a locked
  volume, no Docker, an unreadable registry key.
- **Alternatives:** Raise on the first failure; return partial data silently; return data with a status.
- **Decision:** Each collector returns a frozen DTO with a status (`ok`, `not_present`, `unsupported`,
  `permission_denied`, `unavailable`) and never raises for an expected condition; the snapshot lists
  warnings. Only an unsupported operating system or architecture stops the agent. A GPU is `present` only
  when `nvidia-smi` lists a device (DM-0019); other adapters are reported as `unsupported`. Operating
  system specifics live in `app/osdep.py` only. The machine identity is a name-based UUID of the operating
  system's machine id (the raw identifier is never sent) and falls back to a generated UUID kept in the
  state directory. Docker availability is probed with the Docker SDK and reported, not required.
- **Tradeoffs:** Probe seams (`runner`, readers) are injectable so failure paths can be tested; GPU and
  adapter probes spawn tools at start.
- **Future impact:** Other GPU vendors, accounting for multiple GPUs and disk I/O are additive collectors.

## DM-0032: Agent test strategy: fault injection offline, real coordinator for protocol

- **Date / status:** 2026-11-28 / Accepted.
- **Problem:** DM-0007 forbids mocked infrastructure, but this device cannot run PostgreSQL and Redis
  (DM-0024), and the agent's retry logic depends on failures that a healthy coordinator never produces.
- **Alternatives:** Skip the agent's tests offline; mock the HTTP client; a scripted HTTP endpoint for
  transport failures plus contract tests plus real-coordinator tests.
- **Decision:** Unit tests run real processes, sockets, files and `psutil`. Transport failures (5xx, 401,
  slow, dropped and refused connections, outages) come from `ScriptedCoordinator` in `tests/agent_support.py`, a real
  loopback HTTP server whose answers are scripted. It is never used to prove protocol correctness:
  `test_agent_contract.py` validates the agent's models against the coordinator's own schemas, and
  `tests/integration/test_agent_integration.py` and `tests/e2e/` run against the real coordinator over HTTP
  (the e2e tests start the agent as a separate process). The scheduler is not built, so those tests commit
  a placement through the coordinator's task service, as the existing coordinator tests do. The default
  suite gates the agent at 85 % branch-aware coverage.
- **Tradeoffs:** The unit suite proves behaviour against scripted failures, not against PostgreSQL; the
  integration and e2e suites were written but not run on this device.
- **Future impact:** The same split applies to the Docker engine (real Docker in integration tests).

## DM-0033: Scheduler architecture and decision persistence

- **Date / status:** 2026-11-28 / Accepted. Refines DM-0019 and DM-0023.
- **Problem:** DM-0019 specified a pure placement function and a loop, but not module boundaries, what is
  stored about a decision, or how a decision is explained after the fact.
- **Alternatives:** Separate top-level packages for filters, scoring, explainability and failover; log-only
  explanations; one `tasks.placement` JSON column; two new tables.
- **Decision:** Everything lives in `coordinator/services/scheduler/` (the layout DM-0023 uses for services). A
  pure `DefaultPlacementEngine` composes `FilterChain`, `ScoringEngine`, `HighestScoreSelector` and
  `ExplainabilityEngine`; `SchedulerService` owns all I/O and commits through `TaskService.assign`, which
  re-validates under the node lock. Each stored decision is a `placement_history` row with the full explanation
  as JSONB; notable facts go to `scheduler_events` (migration `0002`). `tasks.placement` keeps the latest
  summary. Unschedulable decisions are stored only when their signature changes.
- **Tradeoffs:** Two additional tables grow with scheduling activity (cascade-deleted with the task; no
  dedicated retention rule yet). Explanations are capped at the 50 best candidates.
- **Future impact:** Alternative engines or selectors plug in behind the contracts. A retention rule and
  event-stream export are additive.

## DM-0034: Container-runtime filter is configurable and off by default

- **Date / status:** 2026-11-28 / Accepted. Amends DM-0019.
- **Problem:** DM-0019 rejects nodes without Docker, but tasks currently run as local processes (Phase 3 agent) and
  the Docker execution plane is Prompt 5. On a machine without Docker every task became unschedulable, which
  the real-service agent tests showed.
- **Alternatives:** Keep the requirement and require Docker everywhere; remove the check; make it a setting.
- **Decision:** `NEXORA_SCHEDULER_REQUIRE_CONTAINER_RUNTIME` (default `false`) drives both the
  `ContainerRuntimeFilter` and the commit-time check in `TaskService.assign`, so the two cannot disagree.
  Deployments with Docker execution turn it on.
- **Tradeoffs:** The default accepts a node that cannot run containers; acceptable until Docker execution exists.
- **Future impact:** Prompt 5 flips the default and adds a failover cause for a lost runtime.

## DM-0035: Weighted scoring model

- **Date / status:** 2026-11-28 / Accepted. Supersedes the scoring section of DM-0019.
- **Problem:** Choose among feasible nodes in a way that is explainable, tunable and stable.
- **Alternatives:** Lowest utilisation only; bin packing only; learned or randomised placement.
- **Decision:** A 0 to 100 score from five components with default weights CPU 30, RAM 30, GPU 25, health 10,
  failures 5, normalised and configurable. CPU and RAM use the larger of reserved (including the task) and
  measured utilisation. A non-GPU task on a GPU node loses `gpu_idle_penalty` (60) points on the GPU component so
  scarce GPU nodes stay free. Health is heartbeat freshness minus a pressure penalty from 80 % load; failures drop
  50 points per failover in the last hour. `spread` is the default, `pack` inverts CPU and RAM. Ties break on
  fewer running tasks, lower measured CPU, earlier registration, then node id.
- **Tradeoffs:** Weights are judgement, not fitted to data; they are exposed so operators can change them, and
  every score component is returned in the explanation.
- **Future impact:** New components (locality, cost) extend the breakdown without changing the contract.

## DM-0036: Failover reuses `queued` and excludes the failed node

- **Date / status:** 2026-11-28 / Accepted.
- **Problem:** A task on a dead node must return to scheduling without losing history, and must not bounce
  back to the node it just left.
- **Alternatives:** A new `reassigning` task state; failing the task; deleting and recreating it.
- **Decision:** `FailoverManager` moves `assigned` tasks at once and `running` tasks after
  `failover_running_grace_seconds` of silence, to `queued` with `status_reason`/event reason `reassigning` (no new
  state; the task state machine is unchanged). A `failover_triggered` scheduler event excludes that node for the
  task for `failover_exclusion_seconds` and feeds the failure penalty. The retry budget is enforced when the
  move is committed. Start-failure rescheduling is opt-in (`failover_reschedule_start_failures`).
- **Tradeoffs:** A running task may have partly executed on the old node (tasks must be idempotent); detection
  latency is interval plus timeout (about 45 s by default).
- **Future impact:** Reasons for finer causes (agent lost task) already exist in `FailoverCause`.

## DM-0037: Scheduler indexes and unenforced requirements

- **Date / status:** 2026-11-28 / Accepted.
- **Problem:** Index only what the new read paths use, and be clear about requirement fields the data model
  cannot enforce yet.
- **Decision:** `placement_history`: `(task_id, decided_at DESC, id DESC)`, `(decided_at DESC, id DESC)` and a
  partial `(node_id, ...) WHERE node_id IS NOT NULL`. `scheduler_events`: per-task, a partial
  failover-by-node index and `(occurred_at)`; the partial index is tiny because failovers are rare. Tags,
  priority and estimated runtime are accepted by the API and carried in decisions, but are not enforced
  because nodes report no tags and tasks have no priority column; `TagFilter` is implemented and tested for
  when node tags exist. "ONLINE or IDLE" in the brief maps to the coordinator statuses `online` and `busy`.
- **Tradeoffs:** Accepting unenforced fields may mislead callers; the API and design page say so.
- **Future impact:** Node labels and a priority column are additive migrations.

_Update (DM-0045): the priority column now exists and orders the queue. Tags and estimated runtime remain
unenforced._

## DM-0038: Execution plane layout, engine selection and one Docker seam

- **Date / status:** 2026-11-28 / Accepted. Refines DM-0025 and DM-0029.
- **Problem:** Tasks must run in containers inside the agent; the Phase 3 agent had one `ExecutionEngine`
  (local processes) and the brief's `agent/app/execution/` tree does not match the repository's layout.
- **Alternatives:** Put container code in the runtime manager; replace the local engine; a parallel
  `agent/app/execution` package.
- **Decision:** A second `ExecutionEngine`, `ExecutionManager` (facade) over `DockerExecutionEngine`, in the
  existing `nexora_agent.execution` package, with `docker/` and `monitoring/` sub-packages. The runtime keeps
  task registry, node state and reporting; the manager owns image, container, logs, monitoring, cleanup and
  result building. `DockerClient` is the single seam to a container runtime: `SdkDockerClient` is the only
  module importing the Docker SDK. The default engine is `docker`; `NEXORA_AGENT_EXECUTION_ENGINE=local`
  selects local processes for development, and the daemon-free test harnesses set it explicitly. Log buffer,
  streamer and publisher already exist (`nexora_agent.logging.LogStreamer`) and are reused, not rebuilt.
- **Tradeoffs:** The brief's module names are mapped, not literal (documented in the execution plane page).
  Making `docker` the default means an agent without Docker fails tasks (as `node` failures) instead of
  silently running them on the host.
- **Future impact:** Another runtime (containerd, Podman API) is another `DockerClient`.

## DM-0039: Result consistency and persistence of execution details

- **Date / status:** 2026-11-28 / Accepted. Extends DM-0016 and DM-0029.
- **Problem:** The coordinator stored only the exit code and reason; the brief asks for container metadata,
  failure metadata, the placement association and an audit trail, and results must survive coordinator
  outages.
- **Alternatives:** A new execution-events table; storing everything in `task_events`; separate upload calls.
- **Decision:** One result request, optional extra fields: `failure_category`, `retryable`, `recovery`,
  `output_bytes` and a bounded `container` document (ids, OOM flag, pull and start seconds, peak memory,
  applied limits, lifecycle timeline). Migration `0003` adds nullable columns to `execution_results` and a
  `placement_id` foreign key (resolved when the result is stored); the lifecycle timeline is the execution
  event audit trail. Old agents and old results are unaffected. The agent writes a result to its state file
  when it is queued (not only after a failure), retries with backoff, and an identical repeat is accepted by
  the coordinator, so a coordinator outage or an agent crash after the task ended does not lose the result.
- **Tradeoffs:** JSONB metadata is not queryable by a typed schema; input is bounded and validated. Per-event
  rows would give finer queries at the cost of a table that grows per container step.
- **Future impact:** Typed columns can be promoted from the JSON where queries need them.

## DM-0040: Container security model

- **Date / status:** 2026-11-28 / Accepted.
- **Problem:** Tasks are untrusted code on operator machines.
- **Decision:** Restrictive defaults, configurable only towards the safe side where it is cheap: read-only
  root, size-limited tmpfs for `/tmp` and `/workspace`, non-root user (root refused), all capabilities dropped,
  `no-new-privileges`, never privileged, no host mounts or Docker socket, no network by default (`none`;
  `bridge` optional, host and shared modes impossible), memory limit with swap disabled, CPU quota, process
  limit, `init`, capped json logs, the task's environment only. Details and tradeoffs are in the security
  model page.
- **Tradeoffs:** The defaults break tasks that need the network, root or large scratch space; the operator opts
  out node-wide. tmpfs disk limits are RAM-backed.
- **Future impact:** A per-task network opt-in, seccomp profiles and sandboxed runtimes (gVisor) are additive.

## DM-0041: Image policy

- **Date / status:** 2026-11-28 / Accepted.
- **Decision:** An allow-list of repository patterns (default `python`, `node`, `ubuntu`; `*` opens it),
  syntax validation, pull policy `if_not_present` (also `always`, `never`), pull retries with backoff for
  transient failures only, serialised concurrent pulls, usage tracking, and an explicit `update`. Digest pins
  are accepted.
- **Tradeoffs:** Tags move; pinning is the task author's job. There is no image garbage collection yet.
- **Future impact:** Registry credentials, digest allow-lists and pruning are additive.

## DM-0042: Log delivery strategy

- **Date / status:** 2026-11-28 / Accepted. Builds on DM-0029.
- **Decision:** Follow stdout and stderr separately with runtime timestamps from the first byte; reconnect from
  the last timestamp with duplicate suppression; drain both streams (up to a timeout) before removing the
  container; recover a lost stream from the runtime's stored logs; deliver through the existing durable
  per-task queue with idempotent (`attempt`, `seq`) writes. Platform events share the channel on the `system`
  stream. Memory is bounded (oldest dropped beyond 50 000 pending entries).
- **Tradeoffs:** No cross-stream ordering guarantee; a killed agent can lose up to one flush interval of fresh
  output; a very long outage beyond the memory bound drops the oldest entries (counted and logged).
- **Future impact:** Disk-backed spill for long outages.

## DM-0043: Failure taxonomy and retry advice

- **Date / status:** 2026-11-28 / Accepted.
- **Decision:** Seven categories (`image_pull`, `container_startup`, `execution`, `timeout`, `oom`, `node`,
  `communication`), each with a structured error, a recommendation and a retry decision (`retry`,
  `retry_elsewhere`, `do_not_retry`). Categories map onto the coordinator's existing termination reasons
  (`image_pull_failed`, `start_failed`, `exited`, `timeout`, `oom_killed`); `communication` is a delivery
  concern and never a task outcome. The agent only advises: the coordinator owns task retries (`max_attempts`,
  opt-in failover), so a lost agent cannot multiply a task.
- **Tradeoffs:** `node` and `container_startup` both report `start_failed`; the category tells them apart.
- **Future impact:** The scheduler can use `retry_elsewhere` to exclude a node without new protocol.

## DM-0044: Watchdog, cleanup and orphan policy; container runtime required by default

- **Date / status:** 2026-11-28 / Accepted. Supersedes the default in DM-0034.
- **Decision:** Every execution ends with removal of its container, volumes, networks and temporary directory,
  confirmed by inspection; a failed cleanup leaves the container tracked until a sweep removes it. Containers
  carry an owner label derived from the agent's state directory; start-up removes all of this agent's
  leftovers, and the watchdog periodically removes untracked ones older than a minimum age, kills containers
  past deadline plus grace, and reports memory pinned at its limit. Because tasks now run in Docker,
  `NEXORA_SCHEDULER_REQUIRE_CONTAINER_RUNTIME` defaults to `true`; nodes on the development local engine need
  it set to `false`.
- **Tradeoffs:** Two agents sharing one state directory would remove each other's containers (the state lock
  already forbids that). The minimum age delays removal of a true orphan by that long.
- **Future impact:** Image pruning joins the sweep.

## DM-0045: Task priority orders the scheduling queue

- **Date / status:** 2026-11-28 / Accepted. Resolves the "no priority column" limitation recorded in DM-0037.
- **Decision:** Tasks have a `priority` (0 to 100, default 0, higher first), settable at submission, stored in a
  new `tasks.priority` column (migration `0004`) and returned in task summaries and details. The scheduler reads
  queued tasks ordered by `priority DESC, created_at, id`, so equal priorities keep FIFO order. The queue index
  became `(priority DESC, created_at, id)`. The idempotency fingerprint ignores a priority of 0, so existing
  keys keep matching requests made before the field existed.
- **Tradeoffs:** Strict priority can starve low-priority tasks while higher ones keep arriving. There is no
  aging and no preemption: a running task is never displaced. Priority does not reserve capacity.
- **Future impact:** Aging, per-owner quotas and preemption can be added without a schema change. Node labels
  (tags) remain a separate, unbuilt feature.

## DM-0046: One aggregated read for the operations console; staleness from live heartbeats

- **Date / status:** 2026-11-28 / Accepted.
- **Decision:** The dashboard needs counts, capacity, trends and recent events together and consistently, so the
  coordinator serves them from `GET /cluster/summary` (aggregate SQL only, never row scans) and the scheduler's
  last cycle from `GET /scheduler/status`; placement history items now carry `task_name`. Capacity is on a
  reservation basis (what the scheduler sees): total, online, reserved and available. A node is "stale" when it
  is not yet offline but its newest heartbeat is older than twice the heartbeat interval; the newest heartbeat
  time comes from the live state in Redis, because PostgreSQL only records `last_seen_at` every
  `liveness_persist_interval_seconds`. The node list and detail now report the later of the two as
  `last_seen_at` for the same reason. Buckets are aligned to the epoch so charts do not shift between polls; a
  window may not exceed 200 buckets.
- **Tradeoffs:** The summary costs about a dozen small queries per call (measured p95 under 50 ms on a small
  cluster); it is not cached. Scheduler status is per coordinator process (`loop_running` and the last cycle are
  in memory), so with several coordinators the answer is that of the instance that served the request.
- **Future impact:** A short cache or materialised counters if clusters grow to thousands of nodes; a shared
  scheduler status through Redis if the coordinator is scaled out.

## DM-0047: Dashboard architecture and the server-side token proxy

- **Date / status:** 2026-11-28 / Accepted.
- **Decision:** The dashboard is a Next.js 15 App Router application (`dashboard/`): route files are Server
  Components that set metadata and pass route parameters to client views, which poll through TanStack Query. The
  browser only talks to the dashboard's own origin. A route handler (`/api/coordinator/[...path]`) forwards
  requests to the coordinator and adds the operator bearer token from server-side environment variables, so the
  token never reaches the browser, a bundle or a cookie. The proxy is an allow-list, not a pass-through: reads
  of `health`, `nodes`, `tasks`, `scheduler` and `cluster`, plus `POST /tasks` and `POST /scheduler/evaluate`.
  Everything agent-facing (register, heartbeat, started, result, log ingestion), the OpenAPI document and path
  traversal are refused with 403. Upstream failures become 502 or 504 with the coordinator's error envelope.
  There is no authentication, RBAC or multi-tenancy (out of scope): anyone who can reach the dashboard acts as
  the operator, so it must be bound to a trusted network.
- **Tradeoffs:** One more hop (about 1 to 3 ms locally). Server components do not prefetch data: the data is
  live and token-gated, polling is the contract, and a prefetch would add server load for a second of faster
  first paint.
- **Future impact:** Operator login replaces the shared token behind the same proxy; server-sent events can
  replace polling on the same route.

## DM-0048: Data layer: validated responses, polling, honest failure states

- **Date / status:** 2026-11-28 / Accepted.
- **Decision:** All HTTP goes through `services/api.ts` (Axios). Every response is parsed with a Zod schema that
  mirrors the coordinator's, so contract drift surfaces as a `CONTRACT_MISMATCH` error in the UI instead of wrong
  numbers. Errors are normalised to one `ApiError` (status, code, correlation id, retryable). TanStack Query
  polls every `NEXT_PUBLIC_REFRESH_INTERVAL_MS` (default 5 s, minimum 1 s) and keeps the last good data on screen
  above an error banner. Lists use keyset cursors with "Load more". Logs are read incrementally with `after_seq`
  and restart when a newer attempt begins. `/health` answers 503 with a body that says which dependency is
  down, which is treated as data. Nothing on screen is invented: empty clusters, empty histories and failed
  requests each have their own state.
- **Tradeoffs:** Polling re-reads loaded pages of long lists; the 200-entry page cap and the "Load more" button
  bound the cost. A strict schema rejects a coordinator that adds an enum value before the dashboard knows it.
- **Future impact:** Schemas can be generated from the OpenAPI document; polling can be replaced by streaming.

## DM-0049: Frontend test strategy

- **Date / status:** 2026-11-28 / Accepted. Answers the open question "browser-level frontend test tooling".
- **Decision:** Vitest with Testing Library covers logic and components; the views are tested against Mock
  Service Worker handlers that serve contract-shaped payloads, with coverage gated at 80 % lines and 75 %
  branches (App Router entry files are excluded because they only compose tested views). Playwright runs the
  production build against a real coordinator on a throwaway PostgreSQL database and a prefixed Redis keyspace,
  seeded only through the public API (nodes register and heartbeat, tasks are placed by the real scheduler,
  started, logged and finished with the calls an agent makes). Error paths intercept the network in the browser.
  Accessibility is checked on every page with axe (serious and critical violations fail the build), and
  page-readiness budgets are asserted as the median of five warm loads (dashboard 2 s, other pages 500 ms).
- **Tradeoffs:** The Playwright suite needs PostgreSQL, Redis, Python and a Chromium download, and takes about
  three minutes. Timings on a slow or memory-starved machine are noisy, so `E2E_PERF_FACTOR` can relax the
  budgets there (the targets themselves stay 2 s and 500 ms).
- **Future impact:** Firefox and WebKit projects, visual regression and a CI job with a larger seeded cluster.

## DM-0050: Whole-system end-to-end harness and fault injection

- **Date / status:** 2026-11-28 / Accepted. Extends DM-0007 and DM-0024.
- **Decision:** The end-to-end scenarios (`tests/e2e/<scenario>/`) run a real coordinator (uvicorn in process, on the
  system clock, with the real scheduler and liveness loops) against real PostgreSQL and Redis, with real agent
  processes. `tests/cluster_support.py` provides the cluster fixture, heartbeat-only virtual nodes for GPU and
  operating-system placement, and a TCP fault proxy (pass, blackhole, reset) for network faults. Several agents on one
  computer share the operating system's machine id and would be one node, so test and rehearsal agents start through a
  launcher that makes each fall back to a generated identity. Faults injected: coordinator outage, Redis unreachable,
  Docker unreachable, agent crash, network blackhole and reset. Blocking agent calls run in a thread so they do not
  freeze the in-process coordinator. Tasks use small resource requests because the scheduler is right to refuse a
  task that does not fit a memory-starved host.
- **Tradeoffs:** The suite takes about six minutes and needs PostgreSQL, Redis and Python only. Container behaviour is
  not covered where no Docker daemon exists (those tests skip). Real-time waits make timing-sensitive assertions
  depend on `eventually` helpers rather than fixed sleeps.
- **Future impact:** Run the container end-to-end tests on a Docker runner in CI; add a soak scenario.

## DM-0051: Benchmark method and reporting

- **Date / status:** 2026-11-28 / Accepted.
- **Decision:** System benchmarks (`benchmarks/system_benchmarks.py`) start a real coordinator subprocess against
  real PostgreSQL and Redis and drive it over HTTP: registration, heartbeats, scheduling, execution, dashboard reads and
  a mixed cluster load. Nodes in the first three are simulated (they speak the real protocol and run nothing);
  execution uses real agents. CPU and memory are metered over the whole process tree because a Windows virtual-environment
  launcher is a parent of the real interpreter. A generator (`benchmarks/report.py`) turns raw JSON into reports with
  charts, and refuses to run unless a hand-written bottleneck and recommendation analysis exists for each suite.
  The scheduler benchmark settings (batch 500, interval 0.5 s) are recorded in the results because they differ from the
  defaults (batch 50, interval 2 s).
- **Tradeoffs:** Results from a shared, memory-starved machine are lower bounds and comparable only with each other.
  Analysis is written by hand and can drift from the data; every report states its limits.
- **Future impact:** Re-run on a dedicated host; add a profiler step for the deep-backlog placement slowdown.

## DM-0052: Dashboard proxy rejects cross-site state-changing requests

- **Date / status:** 2026-11-28 / Accepted. Closes security finding S-01. Amends DM-0047.
- **Decision:** The same-origin proxy adds the operator token to every request it forwards, so a cross-site page that
  could make the browser POST to it would act with the operator's authority. A `POST` now requires a JSON content type
  (a cross-site form cannot send one without a preflight), and is refused when `Sec-Fetch-Site` says `cross-site` or
  `same-site`, or when an `Origin` header names a different host. Requests without browser headers (scripts, `curl`) are
  allowed. The error codes are `UNSUPPORTED_MEDIA_TYPE` and `CROSS_SITE_REQUEST`.
- **Tradeoffs:** Not a substitute for authentication: any local process can still call the dashboard. Origin checks
  assume the dashboard is not reached through a proxy that rewrites `Host`.
- **Future impact:** Operator sign-in (OIDC) makes this a second layer rather than the only one.

## DM-0053: Rehearsal cluster launcher and open-source packaging

- **Date / status:** 2026-11-28 / Accepted.
- **Decision:** `scripts/dev_cluster.py` starts migrations, the coordinator, agents and the dashboard on one machine, and
  can register simulated nodes (Windows, Linux with GPU, macOS) that rehearse tasks through the public API (started, a few
  log lines, success) so the demonstration flow works without real hardware. Screenshots and the demo script state
  when nodes are simulated. The repository is MIT licensed with a code of conduct, contributing guide, security policy,
  issue and pull request templates, a roadmap, and lockstep SemVer (DM-0006) as the versioning strategy.
- **Tradeoffs:** Simulated nodes can hide real-agent problems if mistaken for the real thing; hence the `sim-` names and the
  disclosures.
- **Future impact:** Packaged agent installers and a published container image for the coordinator.
