# Nexora

Nexora is a distributed compute platform that aggregates Windows, Linux and macOS devices into a single
compute fabric: nodes register and report resources, a coordinator schedules tasks onto them, and agents
execute the tasks in Docker containers while streaming logs and metrics to a dashboard.

**Status:** The Phase 2 coordinator is implemented. Its API persists cluster state and accepts
agent reports; it does not select nodes or execute tasks. The agent is the next phase. See the
[coordinator runbook](docs/api/coordinator.md) and [roadmap](docs/product/roadmap.md).

## Components

| Directory | Purpose |
|-----------|---------|
| `coordinator/` | Control plane: cluster state, scheduling, API (FastAPI) |
| `agent/` | Node runtime: resource reporting, heartbeats, remote execution (Python) |
| `dashboard/` | Operator UI (Next.js) |
| `shared/` | Contracts and code shared across components |
| `infra/` | Local infrastructure and scripts |
| `tests/` | Unit, integration and end-to-end tests |
| `benchmarks/` | Reproducible performance measurements |
| `sample-tasks/` | Real workloads used to exercise the platform |
| `docs/` | MkDocs Material documentation source |
| `.claude/` | Project memory, skills and execution records for AI contributors |
| `future/` | Documentation of deferred ideas (AI orchestration, marketplace, multi-tenancy) |

## Verify offline

From a Python 3.12 virtual environment, no local services are needed:

```console
python -m pip install -e ./coordinator -r infra/requirements/dev.txt
python -m pytest
python -m alembic -c coordinator/alembic.ini upgrade head --sql
```

## Provisioned development environment

Prerequisites: Git, Python 3.12+, Docker with Compose v2, Node.js 20+ (needed from the dashboard phase).
Full instructions: [docs/infrastructure/installation.md](docs/infrastructure/installation.md).

```powershell
copy .env.example .env          # then edit the passwords
docker compose up -d            # PostgreSQL + Redis, healthchecked, loopback only
docker compose ps

python -m venv .venv
.venv\Scripts\Activate.ps1      # Linux/macOS: source .venv/bin/activate
pip install -r infra/requirements/docs.txt
mkdocs serve                    # http://127.0.0.1:8000
```

## Key documents

- [Architecture overview](docs/architecture/overview.md)
- [Decisions ledger](DECISIONS.md)
- [Engineering organization](docs/organization/engineering-organization.md)
- [Development workflow](docs/engineering/development-workflow.md)
- [Test strategy](docs/testing/strategy.md)
- [Project memory protocol](.claude/README.md)

## Non-negotiable rules

No mock data, fake APIs, placeholder logic, stub methods or TODO implementations. Architecture,
documentation and tests come before code. Every architectural decision is recorded in DECISIONS.md.
Full list: [.claude/context/engineering-rules.md](.claude/context/engineering-rules.md).

## License

MIT. See [LICENSE](LICENSE).
