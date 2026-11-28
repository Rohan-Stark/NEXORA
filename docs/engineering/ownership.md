# Ownership rules

## Path ownership

| Path | Owner | Required reviewer |
|------|-------|-------------------|
| `coordinator/` | Backend Lead | Staff Engineer |
| `agent/` | Agent Engineer | Backend Lead |
| `dashboard/` | Frontend Lead | Backend Lead |
| `shared/` | Staff Engineer (approval), Backend Lead and Agent Engineer (authors) | All consuming owners |
| `infra/`, `docker-compose.yml`, `.env.example`, `.github/` | DevOps Engineer | Platform Engineer |
| `tests/` | QA Lead | Owner of the code under test |
| `benchmarks/` | Platform Engineer | Staff Engineer |
| `sample-tasks/` | Agent Engineer | QA Lead |
| `docs/architecture/`, `DECISIONS.md` | Staff Engineer | Orchestrator |
| `docs/observability/` | Platform Engineer | Backend Lead |
| `docs/product/` | Product Manager | Orchestrator |
| `docs/` (structure), `CHANGELOG.md`, `README.md`, `mkdocs.yml` | Technical Writer | Staff Engineer |
| `.claude/` | Orchestrator | Technical Writer |
| `future/` | Staff Engineer | Product Manager |

## Rules

1. The owner is accountable for correctness, tests and docs in their path; changes by others need the
   owner's review.
2. Ownership is by role. When human maintainers are named, a `.github/CODEOWNERS` file is added mapping
   these paths to their handles.
3. Cross-path changes list every affected owner in the pull request description.
4. Nobody merges changes to a path they own without a reviewer from the required column.
5. Ownership changes are made by editing this page in a reviewed pull request.
