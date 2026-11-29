# Nexora

**A distributed compute platform that turns the Windows, Linux and macOS machines you already own into one
compute fabric.** Agents on each machine register and report their resources; a coordinator schedules tasks onto
the best node and explains why; agents run each task in a hardened Docker container, stream its logs back and report
the result; an operations console shows all of it live.

> Nexora was developed under the working name DevMesh; the code, packages and settings are named `nexora`.

![Dashboard overview](docs/images/dashboard-overview.png)

*Screenshots come from a one-laptop rehearsal cluster: one real agent plus three simulated nodes (`sim-*`, started with
`scripts/dev_cluster.py --simulated-nodes 3`) that only pretend to run tasks.*

## Why it exists

A tailnet of laptops, desktops and a GPU box is real compute that sits idle. Kubernetes is the wrong tool for it
(it wants homogeneous Linux nodes, a control plane to babysit and a cloud mindset). Nexora is the small, explainable
alternative: **resource-aware scheduling with a stored explanation for every decision**, failover when a node
disappears, and a console that tells an operator what is happening and why.

## What it does

| Capability | Where to see it |
|------------|-----------------|
| Node registration and heartbeats with live CPU, RAM, GPU and disk metrics | Nodes page |
| Scheduling by hard filters (OS, CPU, RAM, GPU, health, Docker) and weighted scores; priority queue | Scheduler page, task detail |
| Placement explanations: which nodes were considered, which filters rejected them, how the rest scored | Scheduler page, `GET /scheduler/explanations/{id}` |
| Hardened container execution (no network, read-only, non-root, capabilities dropped, limits) | Task detail, [execution plane](docs/architecture/execution-plane.md) |
| Live log streaming and result collection (exit code, duration, failure category, retry advice) | Logs page, task detail |
| Failover: a task on a crashed node returns to the queue and runs elsewhere | [failover strategy](docs/architecture/failover-strategy.md) |
| Operations console with charts, filters and a task form | `dashboard/` |

![Task detail with the scheduler's placement explanation](docs/images/task-detail.png)

## Architecture

```mermaid
flowchart LR
    subgraph Operator
        UI["Dashboard<br/>Next.js"]
    end
    subgraph "Control plane"
        API["Coordinator<br/>FastAPI"]
        SCH["Scheduler<br/>+ failover"]
        PG[("PostgreSQL<br/>source of truth")]
        RD[("Redis<br/>live state, disposable")]
    end
    subgraph "Nodes (Windows, Linux, macOS)"
        A1["Agent"] --> D1[["Docker<br/>task containers"]]
        A2["Agent"] --> D2[["Docker"]]
    end
    UI -- "same-origin proxy<br/>(token stays server-side)" --> API
    API --- PG
    API --- RD
    API --- SCH
    A1 -- "register, heartbeat,<br/>report, logs (outbound HTTP)" --> API
    A2 --> API
```

Agents only ever call out to the coordinator (work is delivered in heartbeat responses), so nodes need no open
ports. Details: [system design](docs/architecture/system-design.md), [domain model](docs/architecture/domain-model.md),
[scheduler](docs/architecture/scheduler.md), [deployment](docs/architecture/deployment.md).

## Quick start (about 10 minutes)

Prerequisites: Git, Python 3.12, Node.js 20+, Docker (for PostgreSQL, Redis and, optionally, task execution).

```bash
git clone <this repository> && cd nexora
cp .env.example .env                       # PowerShell: copy .env.example .env  (then set the two passwords)
docker compose up -d                       # PostgreSQL 17 + Redis 7, healthchecked, loopback only

python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\Activate.ps1
pip install -e ./coordinator -e ./agent -r infra/requirements/dev.txt
(cd dashboard && npm ci && npm run build)         # once

python scripts/dev_cluster.py              # migrates, starts coordinator + dashboard + one agent
```

Open <http://127.0.0.1:3000>. No Docker on this machine? Add `--engine local` (tasks run as local processes; for
development only). Want a mixed fleet from one laptop? Add `--simulated-nodes 3`. The launcher prints the
operator token and writes logs to `.nexora-dev/`.

Submit a task from the console (**Tasks, New task**) or the API:

```bash
curl -s -X POST http://127.0.0.1:8000/tasks -H "Authorization: Bearer $OPERATOR_TOKEN" \
  -H "Content-Type: application/json" -H "Idempotency-Key: demo-1" \
  -d '{"name":"hello","image":"python:3.12-alpine","command":["python","-c","print(\"hello from nexora\")"]}'
```

Then watch it move from `queued` to `assigned`, `running` and `success`, read its logs, and open **Scheduler** to see why
that node was chosen. For a real multi-machine cluster (Windows + Linux + macOS over Tailscale) follow
[docs/infrastructure/installation.md](docs/infrastructure/installation.md); the five-minute presentation is
[docs/demo/demo-script.md](docs/demo/demo-script.md).

## Usage

| I want to | Do |
|-----------|----|
| Add a machine | Install the agent there, set `NEXORA_AGENT_COORDINATOR_URL` and `NEXORA_AGENT_JOIN_TOKEN`, run `python -m nexora_agent` |
| Run a GPU task | Submit with `required_resources.gpu: true` (optionally `gpu_model`); only a GPU node is feasible |
| Prefer an OS | `required_resources.os_type: "macos"` (or `windows`, `linux`) |
| Run something first | `priority` 0 to 100 (higher first) |
| See why a task is queued | Task detail, **Placement**, or `GET /scheduler/explanations/{task_id}` |
| Check the platform | **Health** page, or `GET /health` |

API reference: [coordinator](docs/api/coordinator.md), [scheduler](docs/api/scheduler.md), [execution](docs/api/execution.md),
[cluster](docs/api/cluster.md). Interactive OpenAPI at `/docs` when `NEXORA_APP_ENV` is not `production`.

## Quality

| Check | Result |
|-------|--------|
| Unit, integration and end-to-end tests (real PostgreSQL, Redis, agent processes) | see [final report](docs/final-report.md) |
| Whole-system e2e: registration, heartbeats, scheduling, execution, failover, multi-node, full workflow, fault injection | `tests/e2e/` |
| Dashboard: 184 component and view tests, Playwright against a real coordinator, axe accessibility | `dashboard/` |
| Benchmarks with charts, bottlenecks and recommendations | [benchmarks/reports](benchmarks/reports/README.md) |
| Security review, architecture review, observability checklist | [security](docs/security-review.md), [architecture review](docs/architecture-review.md), [observability](docs/observability/checklist.md) |

Run the tests: `python -m pytest -m "unit or integration or e2e"` (needs `NEXORA_TEST_DATABASE_URL` and
`NEXORA_TEST_REDIS_URL`; see [test strategy](docs/testing/strategy.md)).

## Repository layout

| Directory | Purpose |
|-----------|---------|
| `coordinator/` | Control plane: API, scheduler, failover, persistence (FastAPI, SQLAlchemy, Alembic) |
| `agent/` | Node runtime: discovery, heartbeats, Docker execution plane, log streaming |
| `dashboard/` | Operations console (Next.js 15, TypeScript, Tailwind, TanStack Query) |
| `tests/` | Unit, integration and end-to-end suites |
| `benchmarks/` | Load and performance suites with generated reports |
| `scripts/` | `dev_cluster.py` to start a cluster locally |
| `docs/` | MkDocs documentation: architecture, API, runbooks, interview package |
| `.claude/` | Project memory and execution records |

## Documentation

Build the site with `pip install -r infra/requirements/docs.txt && mkdocs serve`. Start with the
[architecture overview](docs/architecture/overview.md), the [decisions ledger](DECISIONS.md) and the
[runbooks](docs/runbooks/node-recovery.md). Interview and presentation material: [docs/interview](docs/interview/project-summary.md).

## Roadmap

Nexora's v1 scope is complete; v2 themes (authentication and per-node credentials, high availability, metrics
storage, tags and labels, a result artefact store) are in [ROADMAP.md](ROADMAP.md).

## Contributing and security

Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md). Report vulnerabilities
privately as described in [SECURITY.md](SECURITY.md). Nexora is for **trusted private networks**: there is no user
authentication or TLS in the application yet (see the [security review](docs/security-review.md)).

## License

MIT. See [LICENSE](LICENSE).
