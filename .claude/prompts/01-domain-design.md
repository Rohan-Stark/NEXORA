# P-01 — Domain design, database modeling, service contracts (Phase 1)

- **Date:** 2026-11-27
- **Intent:** Design the complete domain model before any implementation.
- **In scope:** Bounded contexts; entities (Node, Heartbeat, Task, TaskLog, ExecutionResult); PostgreSQL
  design; state machines; service boundaries; API and DTO contracts; scheduler design; sequence diagrams;
  failure scenarios; test specification; acceptance criteria; documentation updates.
- **Out of scope (hard):** implementation code of any kind (FastAPI, SQLAlchemy, frontend).
- **Stop condition:** After the listed design artifacts are complete, stop and wait for Prompt 2.
- **Outcome:** Complete; approval of DM-0010 to DM-0022 pending (G1). See `execution/phase-1-log.md` and
  `docs/decisions/phase-1-summary.md` for departures from the brief.
- **Source text:** Supplied by the user in chat; this record preserves its binding requirements.
