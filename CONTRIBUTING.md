# Contributing to Nexora

Thank you for considering a contribution. Nexora is a small, opinionated project: changes are welcome when they keep
it correct, explainable and tested.

## Ground rules

1. **No mock data, fake APIs, placeholder logic or TODO implementations.** Code does what it claims or it is not
   merged. Tests run against real PostgreSQL and Redis wherever behaviour depends on them.
2. **Design before code for anything architectural.** Record the decision in [DECISIONS.md](DECISIONS.md) (context,
   decision, tradeoffs, future impact) in the same pull request.
3. **Every change updates the [CHANGELOG](CHANGELOG.md)** under Added, Changed, Removed or Fixed, and the docs it affects.
4. **Tests come with the change.** A bug fix starts with a failing test.
5. **Security-sensitive changes** (authentication, execution, input handling) get a note in the
   [security review](docs/security-review.md).

## Set up

```bash
git clone <your fork> && cd nexora
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -e ./coordinator -e ./agent -r infra/requirements/dev.txt -r infra/requirements/docs.txt
cp .env.example .env && docker compose up -d        # PostgreSQL and Redis
(cd dashboard && npm ci)
```

Tests need real services:

```bash
export NEXORA_TEST_DATABASE_URL=postgresql+asyncpg://nexora:change_me_local_only@127.0.0.1:5432/postgres
export NEXORA_TEST_REDIS_URL=redis://:change_me_local_only@127.0.0.1:6379/15
python -m pytest -m "unit or integration or e2e"     # unit tests only by default
```

## Before you open a pull request

| Check | Command |
|-------|---------|
| Python style and lint | `ruff check . && ruff format --check .` |
| Types (strict) | `mypy --package nexora_coordinator --package nexora_agent` |
| Python tests with coverage (>= 85 %) | `python -m pytest -m "unit or integration or e2e" --cov` |
| Dashboard | `cd dashboard && npm run lint && npm run typecheck && npm run test:coverage` |
| Dashboard end to end | `cd dashboard && npm run build && npm run e2e` |
| Docs build | `mkdocs build --strict` |

CI runs the same checks (`.github/workflows/foundation.yml`).

## Branches, commits and reviews

- Branch from `main`: `feature/<short-name>`, `fix/<short-name>`, `docs/<short-name>`.
- Commit messages: a short imperative summary; explain *why* in the body when it is not obvious.
- One logical change per pull request; keep it reviewable. Fill in the pull request template.
- A maintainer reviews for correctness, tests, docs, security and fit with the architecture. Be ready to iterate.

See [engineering standards](docs/engineering/coding-standards.md), [branching model](docs/engineering/branching-model.md)
and [naming conventions](docs/engineering/naming-conventions.md).

## Versioning

Nexora uses [Semantic Versioning](https://semver.org/) with one lockstep version for the coordinator, agent and
dashboard (DM-0006). Pre-1.0, minor versions may change APIs; every change is in the changelog. The HTTP API is versioned
by `NEXORA_API_VERSION`; database changes are Alembic migrations that never edit history. Release steps:
[release model](docs/engineering/release-model.md).

## Reporting bugs and proposing features

Use the issue templates. Include the version, how you run Nexora, what you expected, what happened and logs with
secrets removed. For vulnerabilities, do **not** open an issue: see [SECURITY.md](SECURITY.md).

By contributing you agree that your contribution is licensed under the [MIT License](LICENSE).
