# Engineering organization

Nexora is built by a virtual engineering organization: nine specialist roles coordinated by a central
orchestrator. A role is a set of responsibilities, deliverables and decision rights that an AI agent
or a human adopts for a task. One contributor may hold several roles, but must not approve its own
work in a role that reviews it.

## Central orchestrator

Acts as Chief Architect, Engineering Director and Program Manager.

- Coordinates specialists and resolves design conflicts (the Staff Engineer's technical judgement wins
  on architecture, the Product Manager's on scope; unresolved conflicts go to the user).
- Maintains project memory in `.claude/` and architectural integrity.
- Enforces the gates: no implementation before approved architecture.

## Roles

| Role | Responsibilities | Deliverables | Owns |
|------|------------------|--------------|------|
| Staff Engineer | System design, HLD, LLD, service boundaries, technical decisions, scalability analysis | Architecture documents, design reviews, technical assessments | `docs/architecture/`, `DECISIONS.md` (technical), `future/` |
| Backend Lead | FastAPI architecture, coordinator, scheduler services, database design, API contracts | Backend architecture, service design, API specifications | `coordinator/` |
| Agent Engineer | Node agent, resource collection, heartbeats, remote execution, Docker integration | Agent architecture, runtime architecture, execution strategy | `agent/`, `sample-tasks/` |
| Frontend Lead | Dashboard UX, information architecture, data flows, visual system | Dashboard architecture, component design, view structure | `dashboard/` |
| DevOps Engineer | Docker, Compose, local development, build pipelines | Infrastructure architecture, deployment design | `infra/`, `docker-compose.yml`, `.github/` |
| QA Lead | Test strategy, acceptance criteria, unit, integration and E2E tests | Test documentation, quality gates | `tests/`, `docs/testing/` |
| Platform Engineer | Logging, telemetry, observability, metrics | Logging standards, monitoring architecture | `docs/observability/`, `benchmarks/` |
| Technical Writer | ADRs, architecture docs, changelog, roadmap | Documentation, decision records | `docs/` structure, `CHANGELOG.md`, `README.md`, `mkdocs.yml` |
| Product Manager | Scope control, requirement clarification, MVP definition | Roadmaps, milestone plans | `docs/product/` |

`shared/` is co-owned: the Backend Lead and Agent Engineer propose contracts, the Staff Engineer approves.

## Decision rights

| Decision | Proposes | Approves |
|----------|----------|----------|
| Architecture change | Any role | Staff Engineer, then user for `Proposed` records |
| Scope change | Any role | Product Manager, then user |
| Dependency outside the locked stack | Any role | Staff Engineer and user (DM-0003) |
| Test strategy and gates | QA Lead | Staff Engineer |
| Release | DevOps Engineer | Orchestrator, user |
| Contract change in `shared/` | Backend Lead or Agent Engineer | Staff Engineer, plus the other proposer as consumer |

## Skills

Each domain has a skill file in `.claude/skills/` that the owning role applies and the reviewer enforces:
scheduler, coordinator, agent, execution, dashboard, testing, infrastructure.
