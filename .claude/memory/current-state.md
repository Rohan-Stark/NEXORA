# Current state

_Last updated: 2026-11-28 (Phase 6 dashboard handoff)_

- **Phase:** operations console delivered as requested in Prompt 6 on top of the coordinator, agent, scheduler and
  execution plane. Prompt 7 has not been started.
- **Dashboard:** `dashboard/` (Next.js 15); see `.claude/context/dashboard-summary.md`. Coordinator additions: task`n  `priority` (migration `0004`), `GET /cluster/summary`, `GET /scheduler/status` (DM-0045, DM-0046).
- **Verified here (Windows, no Docker):** ruff, format, strict mypy, mkdocs strict; Python suite 1673 passed, 8 skipped
  (real-Docker e2e skip); dashboard: tsc, eslint, next build, 184 Vitest tests (99.7 % lines), Playwright 51 of 52
  passed against a real coordinator (the miss is a page-readiness median of exactly 500 ms on this 4 GiB machine,
  KI-18). The real-Docker e2e tests and Chromium-only browser coverage remain open (KI-11, KI-20).
- **Local services:** PostgreSQL 127.0.0.1:5432 (`nexora`, migrated to `0004`), portable Redis 127.0.0.1:56379;
  the Playwright suite uses database `nexora_dashboard_e2e` and Redis db 14 prefix `dashboard-e2e:`.
- **Decisions:** DM-0023/0024 coordinator; DM-0025 to DM-0032 agent; DM-0033 to DM-0037 scheduler;
  DM-0038 to DM-0044 execution plane; DM-0045 to DM-0049 priority, cluster summary, dashboard.
- **Repository:** git on `main`; Phase 6 work is uncommitted and unpushed.

## Earlier handoff (Phase 5)

- **Execution plane:** `agent/execution/` (`ExecutionManager`, `docker/*`, `monitoring/*`, `log_capture.py`,
  `result_collector.py`, `failures.py`, `runtime_state.py`, `execution_event.py`); default engine `docker`,
  `local` opt-in. See `.claude/context/execution-plane-summary.md`.
- **Coordinator:** migration `0003` (execution result metadata, placement association); result request has
  optional failure category, retry advice, output bytes and a bounded container document; container runtime is
  required for placement by default (DM-0044).
- **Verified here (Windows, no Docker):** ruff, format, strict mypy; unit, integration and e2e suites against
  local PostgreSQL and portable Redis (1660 passed, 8 skipped, coverage 92.82 %). The real-Docker e2e tests
  (`tests/e2e/test_docker_e2e.py`) are written and skip without a daemon: they have NOT run anywhere yet.
- **Local services:** PostgreSQL 127.0.0.1:5432 (`nexora`, migrated to `0003`), portable Redis 127.0.0.1:56379.
  Credentials in the git-ignored `.env`. No Docker on this machine (WSL2 present, no distribution).
- **Decisions:** DM-0023/0024 coordinator; DM-0025 to DM-0032 agent; DM-0033 to DM-0037 scheduler;
  DM-0038 to DM-0044 execution plane.
- **Repository:** git on `main`, remote configured (pushed after Phase 4).
