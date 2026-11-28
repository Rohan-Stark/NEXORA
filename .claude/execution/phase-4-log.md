# Phase 4 log

2026-11-28: renamed to Nexora; provisioned `.env` and migrated the `nexora` database; ran the existing
suites against real PostgreSQL and Redis; built the scheduler (DM-0033 to DM-0037); added unit, integration and
benchmark tests; documented design, API and benchmarks.

Findings: no Docker here, so the container-runtime filter became a setting (DM-0034); unschedulable decisions
are deduplicated by signature; decision ordering depends on clock time (tests advance the ManualClock).

Result: 1403 tests passed (unit, integration, e2e) with 92.23 % combined coverage; strict mypy and ruff clean.
