# Current state

_Last updated: 2026-11-28 (Phase 4 scheduler handoff)_

- **Phase:** Scheduler delivered as requested in Prompt 4 on top of the coordinator (Phase 2) and agent
  (Phase 3). The project is named Nexora (renamed from DevMesh). Prompt 5 (Docker execution plane) is next
  and has not been started.
- **Scheduler:** `coordinator/services/scheduler/` (filters, scoring, selection, explainability, failover,
  loop, metrics); migration `0002`; endpoints `POST /scheduler/evaluate`, `GET /scheduler/explanations/{task_id}`,
  `GET /scheduler/history`, `GET /scheduler/metrics`. See `.claude/context/scheduler-summary.md`.
- **Verified here (Windows):** ruff, ruff format and strict mypy clean; default suite 1238 passed (1 skipped);
  full suite including integration and e2e against local PostgreSQL 19 and a portable Redis: 1403 passed,
  combined coverage 92.23 % (gate 85 %).
- **Local services:** PostgreSQL on 127.0.0.1:5432 (database `nexora`, migrated to `0002`), portable Redis on
  127.0.0.1:56379. Credentials are in the git-ignored `.env`; test runs set `NEXORA_TEST_DATABASE_URL` and
  `NEXORA_TEST_REDIS_URL`. No Docker on this machine.
- **Decisions:** DM-0023 to DM-0024 coordinator; DM-0025 to DM-0032 agent; DM-0033 to DM-0037 scheduler.
- **Repository:** git initialized on `main`; nothing committed; no remote.
