# Design review 0001: Phase 1 domain design, database, contracts

- **Review ID:** 0001
- **Date:** 2026-11-27
- **Author role:** Orchestrator, combining Staff Engineer, Backend Lead, Agent Engineer, Frontend Lead,
  Platform Engineer, QA Lead, DevOps Engineer, Technical Writer, Product Manager inputs
- **Reviewer roles:** per the review matrix, all roles for `shared/`-affecting contracts
- **Design documents:** `docs/architecture/domain-model.md`, `database-design.md`, `state-machines.md`,
  `system-design.md`, `api-contracts.md`, `scheduler-design.md`, `sequence-diagrams.md`;
  `docs/testing/test-specification.md`, `acceptance-criteria.md`
- **Related decisions:** DM-0010 to DM-0022

## Summary of the design

Agent-initiated HTTP protocol with dispatch on heartbeat responses; PostgreSQL schema of six tables;
three-state node machine and six-state task machine with attempt fencing; pure placement engine in a
leader-elected loop; tests and acceptance criteria written before any implementation.

## Alternatives considered

Recorded in each decision record. Main rejected options: persistent streams or long-poll for dispatch,
heartbeats persisted per message, JSONB resources, PostgreSQL ENUM types, retry-by-default, measured-usage
scheduling.

## Checklist

- [x] Fits service boundaries (`docs/architecture/service-boundaries.md`, amended by DM-0022)
- [x] Respects DM-0010, DM-0011, DM-0012
- [x] Failure modes enumerated (F-01 to F-20 in system design)
- [x] Security considered (DM-0014, execution skill, authorization rules per endpoint)
- [x] Observability defined (events, metrics, correlation)
- [x] Scalability impact stated (system design capacity check, DM-0017)
- [x] Acceptance criteria listed and testable (AC-*)
- [x] No dependency outside the locked stack (randomized tests use a seeded stdlib generator)
- [x] DECISIONS.md updated

## Findings

| # | Role | Finding | Severity | Resolution |
|---|------|---------|----------|-----------|
| 1 | Staff Engineer | Heartbeat table and "Redis for liveness" (Phase 0) conflict if every heartbeat is persisted | High | DM-0017: sampled persistence and dual-source offline rule |
| 2 | Agent Engineer | Brief's API list has no way to deliver work under DM-0010 | High | DM-0013: dispatch on heartbeat responses; DM-0021: `started` and `result` endpoints |
| 3 | Backend Lead | Brief's Task has no `image`; Docker execution impossible | High | Added `image` (DM-0018) |
| 4 | QA Lead | At-most-once vs at-least-once on node loss was undefined | High | DM-0016: `max_attempts` default 1, fencing by `attempt` |
| 5 | Platform Engineer | Metrics storage still undecided | Medium | Left open (R-06); not required by Phase 1 contracts |
| 6 | Agent Engineer | GPU detection for non-NVIDIA hardware and Docker passthrough is unreliable | Medium | DM-0019 limits the MVP to NVIDIA via `nvidia-smi` (R-11) |
| 7 | Frontend Lead | Dashboard needs metric history and live logs | Low | `history_minutes` on `GET /nodes/{id}`; `after_seq` polling on logs |
| 8 | Product Manager | Drain, removal and cancel in Phase 0 MVP scope exceed the Phase 1 MVP list | Low | Deferred; MVP scope amended |
| 9 | Staff Engineer | Single static operator token has no audit identity | Low | Accepted for MVP (DM-0014); revisit with multi-tenancy |
| 10 | Technical Writer | Phase 0 module names differed from the brief's services | Low | DM-0022 and amendments to Phase 0 documents |

## Result

Design complete. **Approval pending:** the user must approve DM-0010 to DM-0022 (status `Proposed`) before
Phase 2 implementation begins (gate G1). Approver and date: pending.
