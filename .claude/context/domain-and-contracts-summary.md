# Domain and contracts summary (Phase 1)

Condensed for fast loading. Authority: `/DECISIONS.md` (DM-0013 to DM-0022, Proposed until G1 approval),
then the documents named below.

Phase 2: the coordinator implements the twelve operations and six-table baseline. The physical package
is `coordinator/` (import `nexora_coordinator`). Placement selection and the agent are future work.
The default test run is offline; explicit integration selection requires real isolated services (DM-0024).

Phase 3: the agent (`agent/`, import `nexora_agent`) implements the worker side of this contract; see
`agent-runtime-summary.md`. Tasks run as local processes; Docker execution and placement selection remain
future work.

## Bounded contexts

Cluster Management (scope, tokens, policy), Node Management, Task Management (incl. scheduling),
Execution (agent runtime, results, logs), Monitoring (metrics, health).
Detail: `docs/architecture/domain-model.md`.

## Entities and tables

`nodes`, `heartbeats`, `tasks`, `task_logs`, `execution_results`, plus `task_events` (added).
Names carry units (`_mib`, `_seconds`, `_percent`), timestamps end `_at`, enums are lowercase `text` + CHECK.
Detail and constraints: `docs/architecture/database-design.md`.

## State machines

- Node: `online`, `busy`, `offline`. `busy` iff at least one `assigned` or `running` task.
- Task: `created` -> `queued` -> `assigned` -> `running` -> `success` | `failed`; requeue on loss.
- `attempt` fences stale reports; `max_attempts` default 1 (at-most-once); cancel deferred.
Detail: `docs/architecture/state-machines.md`.

## Protocol (DM-0013)

Agent-initiated HTTP/JSON. `POST /nodes/heartbeat` every 5 s carries metrics and `active_tasks`; the response
carries `assignments` and `stop_tasks`. Agent reports via `started`, `result`, `logs`.
Join token -> per-node token (rotated on re-registration by `machine_id`); one operator token.

## Endpoints

Brief's ten (register, heartbeat, GET nodes, GET node, POST tasks, GET tasks, GET task, POST logs,
GET logs, GET health) plus `POST /tasks/{id}/started` and `POST /tasks/{id}/result`.
Detail: `docs/architecture/api-contracts.md`.

## Key parameters

Heartbeat 5 s; persist 30 s; offline after 45 s; loss grace 120 s; assignment timeout 600 s;
allocatable 90 %; log caps 20 000 entries / 10 MiB; retention heartbeats 7 d, logs 14 d, tasks 90 d.
Full table: `docs/architecture/system-design.md`.

## Scheduler

Pure placement engine (filter, score, select) inside a leader-elected loop; reservations not measured
usage; spread default; GPU = single exclusive NVIDIA unit. Detail: `docs/architecture/scheduler-design.md`.

## Tests

IDs `UT-*`, `IT-*`, `E2E-*` in `docs/testing/test-specification.md`; criteria `AC-*` in
`docs/testing/acceptance-criteria.md`; traceability in the test specification.
