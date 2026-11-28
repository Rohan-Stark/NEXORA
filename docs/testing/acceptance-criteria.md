# Acceptance criteria

Status: Phase 1 design, pending G1. Each criterion is measurable and maps to named tests in the
[test specification](test-specification.md). Timings assume default parameters from
[system design](../architecture/system-design.md#configuration-parameters) unless stated.

## Node registration

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-REG-01 | A new agent with a valid join token | It sends a valid register request | Response is 201; one `nodes` row exists with `status = online`, the reported hardware values and `last_seen_at` within 1 s of now; a node token is returned and only its SHA-256 is stored; `config` is present | UT-NODE-01, IT-API-02, IT-AG-01 |
| AC-REG-02 | A registered machine whose agent lost its credentials | It registers again with the same `machine_id` | Response is 200 with the same `node_id`; the old token is rejected with 401 and the new one works; no second row exists | UT-NODE-02, IT-API-02 |
| AC-REG-03 | Any caller | Registering with a missing, wrong, node or operator token | 401; no row created | IT-API-01 |
| AC-REG-04 | A register request with `gpu_present = true` and no `gpu_model` (or other invalid values) | It is sent | 422 `VALIDATION_ERROR` naming the field; no row created | UT-NODE-03, UT-DTO-01 |
| AC-REG-05 | A registered node | An operator calls `GET /nodes` and `GET /nodes/{id}` | The node appears with the measured values it reported (CPU count exact, RAM within 1 % of the OS-reported total) | IT-AG-01, E2E-01 |

## Heartbeats and liveness

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-HB-01 | An online node | A valid heartbeat arrives | Response is 200 with `node_status`; live state in Redis updated; `latest_metrics` reflects the sample; `last_seen_at` is at most 30 s behind real time | UT-HB-01, IT-AG-02, E2E-02 |
| AC-HB-02 | Node A's token | A heartbeat carries node B's `node_id` | 403; nothing stored | UT-HB-06 |
| AC-HB-03 | Last accepted sequence 7 in session S | Sequence 7 or lower arrives again | Response 200; no metric change; no new `heartbeats` row | UT-HB-02 |
| AC-HB-04 | A node heartbeating every 5 s | 60 s elapse | Between 2 and 3 `heartbeats` rows are persisted, not 12 | UT-HB-04, IT-AG-02 |
| AC-HB-05 | An online node | No heartbeat for more than 45 s | Within 50 s the node is `offline`; its `assigned` tasks are requeued; its `running` tasks are not changed | UT-NODE-06, UT-NODE-12, IT-REDIS-01 |
| AC-HB-06 | An offline node | A valid heartbeat arrives | Node becomes `online`, or `busy` if it has active tasks, in the same request | UT-NODE-07, UT-NODE-08 |
| AC-HB-07 | Nodes online with Redis holding their live state | Redis is flushed | No node becomes `offline` while heartbeats continue; no task, node or placement is lost; live state is restored by the next heartbeat | IT-REDIS-02 |
| AC-HB-08 | Any heartbeat | CPU outside 0..100, a non-numeric value, or GPU usage on a GPU-less node | 422; no state change | UT-HB-10 |

## Task submission

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-TASK-01 | A valid task request | `POST /tasks` with the operator token | 201; response status `queued`; one `tasks` row; events `submitted` and `enqueued` exist; `attempt = 0` | UT-TASK-01, E2E-03 |
| AC-TASK-02 | Invalid requests (CPU 0, empty image, reserved env key, `gpu_model` without `gpu`, and so on) | They are submitted | 422 listing the failing fields; no row created | UT-DTO-02, IT-API-05 |
| AC-TASK-03 | A task created with `Idempotency-Key` K | The same body is submitted again with K; then a different body with K | 200 with the same `id`, then 409 `IDEMPOTENCY_KEY_REUSED`; only one row exists | UT-TASK-03, IT-API-04 |
| AC-TASK-04 | 120 tasks in various states | `GET /tasks` is paginated with limit 50, with and without `status` and `node_id` filters | All matching tasks returned exactly once, newest first, `next_cursor` null on the last page | IT-API-03 |
| AC-TASK-05 | An unknown task id | `GET /tasks/{id}` | 404 `TASK_NOT_FOUND` | IT-API-05 |

## Scheduling

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-SCH-01 | Two feasible candidate nodes, one with a GPU | A GPU task is submitted | The GPU node is selected; the other is rejected `gpu_required`; the decision is stored in `placement` | UT-SCH-02, E2E-12 |
| AC-SCH-02 | A Windows and a Linux node | A task requires `os_type = windows` | The Windows node is selected | UT-SCH-04 |
| AC-SCH-03 | No node can satisfy a task | It is submitted | It stays `queued`; `status_reason` is `no_feasible_node` (or `no_nodes_registered`); `placement` lists each node with its rejection codes; it is placed within 2 s (one tick plus commit) after a suitable node appears and heartbeats | UT-SCH-10, UT-SCH-11, E2E-13 |
| AC-SCH-04 | A node with 2 allocatable cores | Three 1-core tasks are submitted | Two are assigned; the third stays `queued` with `insufficient_cpu`; reserved CPU never exceeds allocatable | UT-SCH-05, UT-SCH-06, E2E-13 |
| AC-SCH-05 | An offline node and an online node, both otherwise feasible | A task is scheduled | The online node is selected; the offline node is never selected | UT-SCH-01 |
| AC-SCH-06 | A GPU and a non-GPU node, otherwise equal | A task without GPU requirements is scheduled | The non-GPU node is selected | UT-SCH-08 |
| AC-SCH-07 | Identical inputs | The engine runs repeatedly and with shuffled node order | The decision is identical every time | UT-SCH-12, UT-SCH-09 |
| AC-SCH-08 | Two scheduler instances and a node with one free core and two queued tasks needing one core each | Both try to commit | Exactly one assignment is committed; the other task stays `queued`; no node is over-reserved | IT-DB-07, IT-DB-08 |
| AC-SCH-09 | An older unplaceable task and a newer placeable task | A scheduler pass runs | The newer task is placed; the older remains `queued` | UT-SCH-15 |
| AC-SCH-10 | A node reporting `docker_available = false` | Tasks are scheduled | The node is never selected; rejection `docker_unavailable` is recorded | UT-SCH-01, IT-AG-10 |
| AC-SCH-11 | Two equally scored nodes | A task is scheduled | The node with lower measured CPU is selected; if still equal, the smaller `node_id` | UT-SCH-09 |

## Assignment and execution

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-EXE-01 | A task assigned to an online node | The node's next heartbeat arrives | The response `assignments` contains the task with its `attempt`; it is repeated until the agent reports `started`; the agent starts exactly one container for it | UT-HB-09, IT-AG-03, E2E-05 |
| AC-EXE-02 | An `assigned` task | The agent reports `started` with the current `attempt` | Task is `running`; `started_at` set; `run_count` 1; node `busy`; a repeat returns 200 with no change | UT-TASK-05, IT-AG-03 |
| AC-EXE-03 | A running task | Log batches (including a resent batch) arrive | Entries are stored in `seq` order with no duplicates; the response reports `accepted` and `duplicates` correctly | UT-LOG-01, IT-DB-10, IT-AG-04 |
| AC-EXE-04 | A running task whose command exits 0 | The agent reports the result | Task `success`; `execution_results` row with `success = true`, `exit_code = 0`; `completed_at` set; node `online` if idle; `GET /tasks/{id}` embeds the result | UT-TASK-06, IT-AG-04, E2E-06, E2E-07 |
| AC-EXE-05 | A task whose command exits non-zero | The result is reported | Task `failed`; `termination_reason = exited`; the exit code is stored; no retry | UT-TASK-07, IT-AG-05, E2E-08 |
| AC-EXE-06 | A task exceeding `timeout_seconds` | The agent's timer fires (or the coordinator backstop after `timeout + 120 s`) | Container stopped; task `failed`, `termination_reason = timeout` | UT-TASK-11, IT-AG-05 |
| AC-EXE-07 | A container killed for exceeding its memory limit | The agent reports it | Task `failed`, `termination_reason = oom_killed` | UT-TASK-07, IT-AG-05 |
| AC-EXE-08 | An image that cannot be pulled | The agent reports `image_pull_failed` while `assigned` | Task `failed` directly from `assigned`; `started_at` null; node returns to `online` | UT-TASK-13 |
| AC-EXE-09 | A task requeued to a new attempt | The old attempt's agent reports | 409 `STALE_ATTEMPT`; task state and logs unchanged | UT-TASK-08, IT-API-08 |
| AC-EXE-10 | A task producing more than the log cap | Logs are ingested | Entries up to the cap stored; the rest dropped; `truncated = true` on responses and in `GET /tasks/{id}`; exactly one system marker entry | UT-LOG-04 |
| AC-EXE-11 | A task assigned to node A | Node B reports `started`, `result` or logs for it | 403; no change | UT-TASK-14, IT-API-07 |
| AC-EXE-12 | Any started task | Its container is inspected | Limits equal the request (CPU, memory), non-root, not privileged, no Docker socket, labeled `nexora.task` and `nexora.execution` | IT-AG-11 |

## Failure handling

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-FAIL-01 | A running task; its node loses connectivity | The node returns within 120 s of being marked `offline` | The task never leaves `running`; it later finishes normally with complete logs | IT-AG-06, E2E-09 |
| AC-FAIL-02 | A running task with `max_attempts = 1` | Its node stays offline beyond 120 s | Task `failed` with result `lost`; event `node_lost` | UT-TASK-09, E2E-10 |
| AC-FAIL-03 | A running task with `max_attempts = 2` and another capable node | Its node stays offline beyond 120 s | Task returns to `queued`, is placed on the other node as attempt 2, and completes there | UT-TASK-09, E2E-11 |
| AC-FAIL-04 | The lost node comes back with its stale container | It sends a heartbeat | The response `stop_tasks` includes the stale attempt; the container is stopped; later reports from it get 409 | UT-HB-07, IT-AG-09, E2E-11 |
| AC-FAIL-05 | An `assigned` task on a node that goes offline | The node is marked `offline` | The task is `queued` again within one sweeper tick; `max_attempts` budget unchanged | UT-TASK-10 |
| AC-FAIL-06 | Running tasks and online nodes | The coordinator is restarted | After it is up, state is identical to before; agents resume without re-registration; the tasks complete | IT-AG-08, E2E-14 |
| AC-FAIL-07 | A running task | The agent restarts and the container is gone | After 2 consecutive heartbeats without the task, the loss policy applies (`agent_lost_task`) | UT-HB-08, IT-AG-07 |

## Logs

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-LOG-01 | A task with 25 log entries | `GET /tasks/{id}/logs` is called with `limit = 10` and `after_seq` from the previous page | Three pages (10, 10, 5), ordered, complete, no repeats; `min_level` and `stream` filters apply | UT-LOG-05, UT-LOG-09 |
| AC-LOG-02 | Logs sent for a task assigned to another node, for a stale attempt, or after the late-log grace | The batch is posted | 403, 409 `STALE_ATTEMPT`, or 409 respectively; nothing stored | UT-LOG-06 to UT-LOG-08 |
| AC-LOG-03 | Logs, heartbeats and terminal tasks older than their retention | The janitor runs | Expired rows are deleted (tasks cascade to their children); newer rows remain | IT-DB-09 |

## Health

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-HLT-01 | PostgreSQL and Redis available | `GET /health` | 200 `ok` with both checks `ok`, within 500 ms | IT-API-10 |
| AC-HLT-02 | PostgreSQL stopped | `GET /health` and any data endpoint | 503 with `unavailable`; recovery without restart once PostgreSQL returns | IT-API-09 |
| AC-HLT-03 | Redis stopped | `GET /health` and a heartbeat | `degraded` with 200; heartbeats still accepted | IT-REDIS-03 |
| AC-HLT-04 | Dependencies down | `GET /health?probe=live` | 200 | IT-API-10 |

## Authentication and authorization

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-AUTH-01 | No token or an invalid token | Any endpoint except `GET /health` is called | 401 with the error envelope | IT-API-01 |
| AC-AUTH-02 | A node token | An operator endpoint (for example `POST /tasks`) is called | 401 `INVALID_TOKEN` | IT-API-01 |
| AC-AUTH-03 | A rotated-out node token | Any node endpoint is called | 401 `INVALID_TOKEN` | UT-NODE-10, IT-API-02 |

## API conformance

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-API-01 | Any endpoint | It succeeds or fails | The body matches the contract exactly (no missing or extra fields; timestamps UTC with `Z`; enums lowercase); errors use the envelope with a stable code and no stack trace, SQL or secret | UT-DTO-05, UT-DTO-06, IT-API-11 |
| AC-API-02 | A request with or without `X-Correlation-Id` | Any endpoint is called | The same (or a generated) identifier is returned on the response and appears in the log lines for the request | IT-API-06 |
| AC-API-03 | Out-of-range pagination, filters, result payloads or oversized bodies | They are sent | 422 (or 413 for size) with the failing field named | UT-DTO-03, UT-DTO-04, IT-API-12 |

## State integrity and data

| ID | Given | When | Then | Verified by |
|----|-------|------|------|-------------|
| AC-STATE-01 | Any node or task state | A transition not in the state-machine tables is requested | It is rejected; state and events are unchanged | UT-NODE-09, UT-TASK-04 |
| AC-STATE-02 | Concurrent transitions, a mid-transition failure, or concurrent assign and complete | They occur | Exactly one concurrent transition wins; a failed transition leaves no partial state; node `busy` iff active tasks exist | IT-DB-06, IT-DB-11, IT-DB-12 |
| AC-DB-01 | The migrated schema | Rows violating any documented constraint are inserted | The database rejects each | IT-DB-02 to IT-DB-05 |
| AC-DB-02 | An empty PostgreSQL | Migrations run up, down, up | Each completes and yields the designed schema | IT-DB-01 |

## Phase 1 exit checklist

- [ ] Every criterion above is implemented as a failing test before its feature (G2).
- [ ] Every test in the specification is traceable to at least one criterion.
- [ ] Any criterion changed in a later phase is changed here first, through review.
