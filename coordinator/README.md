# coordinator

Control plane: cluster state, scheduling, task lifecycle, API for dashboard and agents, log ingestion.

- **Owner:** Backend Lead. **Skill:** `.claude/skills/coordinator_skill.md`, `scheduler_skill.md`.
- **Stack:** Python 3.12+, FastAPI, SQLAlchemy, Alembic, PostgreSQL, Redis, structlog.
- **Install from the repo root:** `python -m pip install -e ./coordinator`. The import name is `nexora_coordinator`.
- **Entry point:** `nexora_coordinator.main:create_app` (factory). `python -m nexora_coordinator` starts the configured server.
- **Offline workflow and deployment:** [coordinator operations](../docs/api/coordinator.md).
- **Boundary:** services and repositories live in this directory. The scheduler has an interface and a transactional placement commit, not a selection algorithm.
