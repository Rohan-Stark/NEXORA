# Skill: coordinator

**Owner:** Backend Lead. **Reviewer:** Staff Engineer.

## Responsibilities

Cluster state, API contracts, orchestration.

## Rules

1. Contracts first: the approved `docs/architecture/api-contracts.md` is the source of truth; request and
   response models in `shared/` mirror it exactly and are tested against it before handlers exist.
2. Modular monolith (DM-0012, DM-0022): modules `api`, `nodes`, `heartbeats`, `tasks`, `scheduler`, `logs`. A
   module reads another module's data only through its interface; cross-module state changes share one
   transaction.
3. PostgreSQL is authoritative (DM-0011). Schema changes only through Alembic migrations; every migration
   is reversible or its irreversibility is justified in the migration. The schema is
   `docs/architecture/database-design.md`.
4. The coordinator never dials agents (DM-0010, DM-0013). Work reaches agents in heartbeat responses.
5. All I/O is async. No blocking calls on the event loop.
6. State machines (node, task) follow `docs/architecture/state-machines.md`: transitions are one
   compare-and-set update plus a `task_events` row in one transaction, with tests for every illegal
   transition.
7. Errors use one documented error shape; no leaking of internal exceptions or stack traces to clients.
8. Authentication and authorization on every endpoint from the first one written.
9. Logging per `docs/observability/standards.md`.

## Done when

Contract tests pass against a running coordinator with real PostgreSQL and Redis; migrations apply to
an empty database and roll back cleanly.
