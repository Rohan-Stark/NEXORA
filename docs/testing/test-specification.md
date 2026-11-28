# Test specification

Status: Phase 1 design, pending G1. Policy: DM-0007 and [test strategy](strategy.md). No test code exists
yet; this document is what the Phase 2 onward test-first step (G2) implements. Acceptance criteria:
[acceptance criteria](acceptance-criteria.md). The mapping is in the traceability matrix at the end.

## Conventions

| Topic | Rule |
|-------|------|
| IDs | `UT-<AREA>-nn` unit, `IT-<AREA>-nn` integration, `E2E-nn` end to end |
| Markers | `unit`, `integration`, `e2e`; GPU hardware tests additionally `gpu` and are skipped (with a reported reason) on machines without a usable GPU |
| Infrastructure | Integration and E2E use real PostgreSQL, Redis and Docker from Compose. No mocks, no SQLite |
| Unit inputs | Plain explicit values built per test. The placement engine, state-transition tables, validators and liveness arithmetic are pure functions, so no collaborators need substituting |
| Time | Unit tests pass the current time as a parameter. Integration and E2E run the real clock with shortened timing parameters (for example heartbeat 1 s, persist 4 s, offline after 8 s, loss grace 6 s) that still satisfy `offline_after > persist + heartbeat` |
| Isolation | One database (created from migrations) and one Redis logical database per xdist worker; containers labeled `nexora.test=<run id>` and removed in teardown |
| Data | A test creates its own nodes and tasks. Node descriptions in API-level tests are explicit request values; E2E tests use real agents reporting measured values |
| Randomized tests | Seeded with a fixed seed printed on failure (no property-testing dependency, per DM-0003) |

## Unit tests

### Node Service (`UT-NODE`)

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| UT-NODE-01 | No node with `machine_id` M | Register with valid payload | Node `online`; `last_seen_at` set; a token is returned; only its SHA-256 is stored |
| UT-NODE-02 | Node exists for M with token T1 | Register again with changed hostname | Same `node_id`; hostname updated; token T2 issued; T1 no longer verifies; status unchanged |
| UT-NODE-03 | None | Register with `gpu_present = true` and no model, and with `gpu_present = false` and a model | Both rejected with validation errors |
| UT-NODE-04 | Node `online`, no active tasks | `refresh_activity` after one task becomes `assigned` | Node `busy` |
| UT-NODE-05 | Node `busy` with one active task | `refresh_activity` after the task is terminal | Node `online` |
| UT-NODE-06 | Node `online` with `last_seen_at` 60 s ago and no Redis key | Liveness check with `offline_after = 45` | Node `offline`, `status_changed_at` updated |
| UT-NODE-07 | Node `offline`, no active tasks | `record_liveness` | Node `online` |
| UT-NODE-08 | Node `offline` with one `running` task | `record_liveness` | Node `busy` |
| UT-NODE-09 | One node in each state | Attempt every (from, to) pair not in the transition table | Each is rejected with an invalid-transition error; no state changes |
| UT-NODE-10 | Nodes with tokens T1 (rotated out) and T2 (current) | Verify T1, T2, an empty token, a token of the wrong kind | Only T2 identifies the node |
| UT-NODE-11 | Node 8 cores, 16 384 MiB; task A (2 cores, 1 024 MiB) `assigned`, task B (1.5 cores, 2 048 MiB) `running`, task C (4 cores, 4 096 MiB) `success` | Compute allocation | Reserved 3.5 cores and 3 072 MiB; `active_tasks` 2; terminal task C excluded |
| UT-NODE-12 | Node `online` and live (Redis key present) but `last_seen_at` 40 s old | Liveness check | Stays `online` (both sources must be stale) |

### Heartbeat Service (`UT-HB`)

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| UT-HB-01 | Node `online`; agent clock 1 h ahead | Process a valid heartbeat | Live state records coordinator receipt time; agent clock ignored |
| UT-HB-02 | Session S, last accepted sequence 7 | Process sequences 7, 5, 8 | 7 and 5 produce no metric update; 8 does; every call returns a response |
| UT-HB-03 | Session S at sequence 120 | Process session S2 with sequence 0 | Accepted as a new session |
| UT-HB-04 | `persisted_at` 10 s, 31 s, absent | Persist decision with interval 30 s | no, yes, yes |
| UT-HB-05 | `persisted_at` 5 s ago | Heartbeat flips `docker_available` | Persist decision yes |
| UT-HB-06 | Token of node A | Heartbeat carries `node_id` of B | Forbidden; nothing stored |
| UT-HB-07 | `active_tasks` contains task X in state `success`, task Y requeued, task Z unknown | Reconcile | `stop_tasks` has X, Y, Z with reasons `finished`, `stale_attempt`, `unknown_task` |
| UT-HB-08 | Task `running` on node, missing from `active_tasks` | Reconcile on 1st then 2nd consecutive heartbeat; second case: task started 3 s ago | 1st: no action; 2nd: loss candidate; started 3 s ago: exempt; reappearance resets the counter |
| UT-HB-09 | Two tasks `assigned` to node, one acknowledged (`running`) | Reconcile | `assignments` contains only the unacknowledged task with its current `attempt` |
| UT-HB-10 | Heartbeats with CPU -1, 100.1, NaN; GPU usage on a node without GPU | Validate | Each rejected |

### Task Service (`UT-TASK`)

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| UT-TASK-01 | None | Create a valid task | Persisted `queued`; events `submitted` then `enqueued`; `attempt = 0` |
| UT-TASK-02 | None | Create with only `name` and `image` | Defaults: 1.0 CPU, 512 MiB, no GPU, timeout 3600, `max_attempts` 1, `task_type` `container` |
| UT-TASK-03 | Task created with key K and body B | Create with K and B; create with K and B' | Same task returned; second call fails with key-reused |
| UT-TASK-04 | None | For every (from, to) status pair, request the transition | Exactly the pairs in the state-machine table succeed; all others rejected |
| UT-TASK-05 | Task `assigned`, attempt 1 | `started(attempt 1)` | `running`; `run_count` 1; `started_at` set; event `started`; repeat is a no-op success |
| UT-TASK-06 | Task `running` | Result `exited`, code 0, 12.5 s | `success`; result row `success = true`; `completed_at` set |
| UT-TASK-07 | Task `running` | Results: `exited` 3; `oom_killed`; `timeout` | `failed` each; matching `termination_reason`; `success = false` |
| UT-TASK-08 | Task `running`, attempt 2 | Report for attempt 1; report for attempt 3 | `STALE_ATTEMPT` for 1; rejected for 3; state unchanged |
| UT-TASK-09 | Task `running`, node lost beyond grace | Loss policy with (`run_count`, `max_attempts`) = (1,1), (1,2), (2,2), (1,5) | failed (`lost`), queued, failed (`lost`), queued |
| UT-TASK-10 | Task `assigned` for 601 s | Assignment-timeout sweep | `queued`, `assigned_node_id` null, `attempt` unchanged, `run_count` unchanged |
| UT-TASK-11 | Task `running` with `timeout_seconds` 60, started 190 s ago, node alive | Run-timeout sweep | `failed`; result `timeout`; event reason `run_timeout`; node listed in `stop_tasks` |
| UT-TASK-12 | Task `success` with stored result | Same result again; a different result | Same: success with no change; different: invalid-transition |
| UT-TASK-13 | Task `assigned` | Result `image_pull_failed` | `failed`; `started_at` null; result with null exit code and duration |
| UT-TASK-14 | Task `running` on node A | Result reported by node B with the current attempt | Forbidden |

### Scheduler Service and placement engine (`UT-SCH`)

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| UT-SCH-01 | One node violating exactly one filter each: offline, docker unavailable, wrong OS, no GPU, GPU busy, wrong GPU model, low CPU, low memory, overloaded | Decide for a matching task | Each node rejected with exactly its rejection code |
| UT-SCH-02 | Nodes A (no GPU) and B (GPU) | Decide a GPU task | B selected; A rejected `gpu_required` |
| UT-SCH-03 | Nodes with GPUs `RTX 4090` and `RTX 3060` | Decide a task requiring `rtx 3060` | The 3060 node (case-insensitive) |
| UT-SCH-04 | Linux and Windows nodes | Decide `os_type = windows` and an unconstrained task | Windows node; any feasible node |
| UT-SCH-05 | Node 8 cores, reserved 6.5, `allocatable_fraction` 0.9 | Decide 1.0 core, then 0.8 | Free CPU is 0.7: both rejected `insufficient_cpu`; 0.7 accepted |
| UT-SCH-06 | Node 16 384 MiB, reserved 13 000, fraction 0.9 | Decide 1 700 MiB and 1 800 MiB | Free memory 1 745.6: first accepted, second rejected |
| UT-SCH-07 | Two feasible nodes, 20 % and 60 % reserved | Spread, then pack | Spread picks the 20 % node; pack picks the 60 % node |
| UT-SCH-08 | CPU task; nodes A (GPU) and B (no GPU), otherwise equal | Decide | B (GPU waste penalty 30) |
| UT-SCH-09 | Equal scores; measured CPU 40 % and 10 %; third case with unknown | Decide | Lower measured CPU wins; unknown loses; then smallest `node_id` |
| UT-SCH-10 | No feasible node | Decide | `unschedulable`; each candidate lists all rejections; summary names the most common code |
| UT-SCH-11 | No nodes at all | Decide | `unschedulable` with reason `no_nodes_registered` |
| UT-SCH-12 | A fixed scenario | Decide with the node list in 100 shuffled orders | Identical decision every time |
| UT-SCH-13 | 500 random scenarios from a fixed seed | Decide and verify | Every selected node satisfies every hard constraint; no selected node's free CPU or memory goes negative; unschedulable only when no node is feasible by brute-force check |
| UT-SCH-14 | 80 nodes | Decide | `candidates` has at most 50 entries, accepted first; decision unaffected |
| UT-SCH-15 | Tasks T1 (unplaceable, oldest), T2 (placeable) | One loop pass over an in-memory snapshot | T2 placed, T1 stays queued with a reason; in-memory reservations reduce capacity for later tasks in the pass |

### Log Service (`UT-LOG`)

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| UT-LOG-01 | Seq 0..9 stored | Ingest seq 5..14 | 5 accepted, 5 duplicates |
| UT-LOG-02 | None | Ingest entries with level `fatal`, stream `stdin`, negative seq | Rejected as validation errors |
| UT-LOG-03 | None | Ingest a 20 000-byte message | Stored at 8 192 bytes ending with the truncation marker |
| UT-LOG-04 | Entry cap 100, 98 stored | Ingest 5 entries | 2 accepted, 3 dropped, `truncated`; one system marker entry written once; later batches fully dropped |
| UT-LOG-05 | 25 stored entries | Page with limit 10 using `next_after_seq` | Three pages of 10, 10, 5; ordered; no gaps or repeats |
| UT-LOG-06 | Task attempt 2 current | Ingest for attempt 1 | `STALE_ATTEMPT` |
| UT-LOG-07 | Task assigned to node A | Ingest from node B | Forbidden |
| UT-LOG-08 | Task terminal 601 s ago, grace 600 s | Ingest | Rejected |
| UT-LOG-09 | Entries at all four levels | Query `min_level = warning` | Only `warning` and `error` |

### Validation of DTOs (`UT-DTO`)

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| UT-DTO-01 | None | Validate registration payloads: each field missing, wrong type, out of range, unknown extra field | Rejected with the failing field named |
| UT-DTO-02 | None | Validate task creation: empty image, uppercase repository, bad digest, empty `command` array, `NEXORA_X` env key, 65 env entries, CPU 0, memory 8, `gpu_model` without `gpu` | Each rejected |
| UT-DTO-03 | None | Validate result payloads: `exited` without code, `lost` from an agent, negative duration | Each rejected |
| UT-DTO-04 | None | Validate pagination and filter parameters: `limit` 0 and 201, malformed cursor, unknown status | Each rejected |
| UT-DTO-05 | None | Serialize every response DTO | Timestamps UTC with `Z`; enums lowercase; no field outside the contract |
| UT-DTO-06 | None | Error envelope for each error code | Shape matches; no stack trace or SQL |

## Integration tests

### Coordinator and database (`IT-DB`)

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| IT-DB-01 | Empty PostgreSQL | Upgrade to head, downgrade to base, upgrade again | All succeed; schema equals the design |
| IT-DB-02 | Migrated database | Insert rows violating each `ck_` constraint (one per case) | Each rejected by the database |
| IT-DB-03 | Node with `machine_id` M in scope S | Insert another with the same pair; same machine in scope S2 | First rejected; second accepted |
| IT-DB-04 | Task with logs, result, events; node referenced | Delete the task; delete the node | Task delete cascades to children; node delete is rejected |
| IT-DB-05 | Task with key K | Insert another with K in the same scope; with NULL keys twice | First rejected; NULL keys allowed |
| IT-DB-06 | Task `queued` | Two sessions run the `queued -> assigned` compare-and-set concurrently | Exactly one succeeds; one event row |
| IT-DB-07 | Two sessions | Both call the scheduler advisory lock | Exactly one acquires it; after the first disconnects, the other can |
| IT-DB-08 | Node with 1 free core; two queued tasks each needing 1 core | Two concurrent placement commits | One succeeds; the other reports `placement_conflict`; reserved CPU never exceeds allocatable |
| IT-DB-09 | Heartbeats, logs and terminal tasks older and newer than the retention limits | Run the janitor | Old rows removed (with cascades); new rows untouched; bounded batches |
| IT-DB-10 | Existing log (task, attempt, seq) | Concurrent inserts of overlapping batches | Exactly one row per key; tallies on `tasks` equal inserted rows and bytes |
| IT-DB-11 | A transition inside a transaction | Force a failure after the update, before the event insert | Rollback leaves neither status change nor event |
| IT-DB-12 | 20 concurrent assign and complete operations on one node | Run them | Invariant holds: `busy` iff at least one active task |

### Coordinator and Redis (`IT-REDIS`)

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| IT-REDIS-01 | Heartbeat accepted | Wait `offline_after` with no heartbeat | Live key expires |
| IT-REDIS-02 | Nodes with tasks running | `FLUSHDB` Redis | No node marked offline within `offline_after`; next heartbeat restores live state; no task, node or placement lost |
| IT-REDIS-03 | Redis stopped | Send heartbeats; query `/health` | Heartbeats accepted; `last_seen_at` updated by the fallback; health `degraded` with HTTP 200 |

### API contract (`IT-API`), running coordinator with real PostgreSQL and Redis

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| IT-API-01 | Stack up | Call every endpoint with no token, wrong-kind token, valid token | Matches the authentication table: 401, 401, 2xx or the endpoint's error |
| IT-API-02 | Stack up | Registration happy path and re-registration | 201 then 200; token rotation; row state matches |
| IT-API-03 | 120 nodes and 120 tasks | Paginate `GET /nodes` and `GET /tasks` with limit 50, filters, no filters | Complete, ordered, no duplicates; cursor stable under inserts |
| IT-API-04 | Task submitted with key | Repeat | 200 with the same task; changed body: 409 |
| IT-API-05 | Valid and invalid bodies for every `POST` | Send | 201/200 or 422 with the documented error shape and `correlation_id` |
| IT-API-06 | `X-Correlation-Id` supplied or absent | Call any endpoint, trigger an error | Echoed or generated; appears in the structured log line |
| IT-API-07 | Task assigned to node A | Node B calls `started`, `result`, `logs` | 403 each |
| IT-API-08 | Task requeued after attempt 1 | Old node reports attempt 1 | 409 `STALE_ATTEMPT` |
| IT-API-09 | PostgreSQL container stopped | Call an endpoint and `/health` | 503 `SERVICE_UNAVAILABLE`; health `unavailable`; recovery after restart without restarting the coordinator |
| IT-API-10 | Stack up | `GET /health?probe=live` and default | Live is 200 even with dependencies down; ready reflects them |
| IT-API-11 | Response bodies of all endpoints | Validate against `api-contracts.md` shapes | Conform; no extra or missing fields |
| IT-API-12 | Body over limits | Oversized log batch and 501-entry batch | 413 and 422 |

### Coordinator and agent (`IT-AG`), real coordinator, real agent, real Docker

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| IT-AG-01 | Fresh agent, valid join token | Start the agent | Node registered with measured resources equal to psutil reference readings (CPU count exact, RAM within 1 %); credentials stored locally |
| IT-AG-02 | Registered agent, heartbeat 1 s | Observe 30 s | Heartbeats arrive with jitter; sequence increases by 1; persisted rows about every persist interval |
| IT-AG-03 | Agent online; submit a task | Observe | Assignment arrives in a heartbeat response; agent starts exactly one container despite the repeated assignment; `started` reported once |
| IT-AG-04 | Task `python:3.12-alpine` printing 3 lines to stdout and 1 to stderr, exit 0 | Run | Logs stored in order with correct streams and levels; result `exited`, code 0, duration plausible; node returns to `online` |
| IT-AG-05 | Tasks: exit 3; allocates beyond its memory limit; sleeps past `timeout_seconds` | Run each | `failed` with `exited` 3; `oom_killed`; `timeout`; container removed each time |
| IT-AG-06 | Running task | Drop network between agent and coordinator for 5 s, then restore | Agent reconnects with backoff, buffered logs delivered with no gaps or duplicates, task completes normally |
| IT-AG-07 | Running task | Kill the agent process; restart; second case: also remove the container while the agent is down | Case 1: agent resumes the task and completes it. Case 2: loss policy applied after 2 heartbeats |
| IT-AG-08 | Running task | Restart the coordinator | Agent retries; state intact; task completes |
| IT-AG-09 | Task requeued to node B while node A's container still runs | Reconnect node A | Node A receives `stop_tasks`, stops and removes the container; its late reports are rejected |
| IT-AG-10 | Agent online | Stop the Docker daemon, then start it | `docker_available` false then true in node detail; node not selected while false; agent does not crash |
| IT-AG-11 | Agent online | Submit a task with 1 core, 256 MiB | Container created with matching CPU and memory limits, non-root, no privileged mode, no Docker socket mount, labeled `nexora.task` and `nexora.execution` |

## End-to-end tests (`E2E`)

A full stack: coordinator, PostgreSQL, Redis, at least one real agent on the test host, Docker. Tests
call only the public API.

| ID | Preconditions | Actions | Expected |
|----|---------------|---------|----------|
| E2E-01 Register node | Stack up, no nodes | Start an agent | `GET /nodes` lists one `online` node with the machine's measured CPU, RAM, OS, hostname |
| E2E-02 Send heartbeat | Node registered | Wait three heartbeat intervals | `last_seen_at` advances; `latest_metrics` present with values in range |
| E2E-03 Submit task | Node online | `POST /tasks` | 201, status `queued`; `GET /tasks/{id}` shows events `submitted`, `enqueued` |
| E2E-04 Assign task | Task queued, node online with capacity | Wait | Status `assigned` within one tick; `placement` names the node with candidates and reasons; node `busy` |
| E2E-05 Execute task | Task assigned | Wait | Status `running`; logs appear incrementally via `GET /tasks/{id}/logs?after_seq=` |
| E2E-06 Return result | Task running a command that prints and exits 0 | Wait | Status `success`; `result.success` true, `exit_code` 0, `output_location` set; node back to `online` |
| E2E-07 Full flow | Fresh stack and agent | Register, heartbeat, submit a CPU task (prime counting in `python:3.12-alpine` for 10 s), follow logs to completion | Every state in order `queued, assigned, running, success`; events match; logs complete and ordered; duration within 20 % of wall-clock |
| E2E-08 Failing task | Node online | Submit a task exiting 2 | `failed`, `termination_reason` `exited`, `exit_code` 2, not retried |
| E2E-09 Disconnect and return | Task running 60 s, shortened timings | Block the agent's network for longer than `offline_after` but shorter than the loss grace; restore | Node `offline` then `busy`; task never leaves `running`; finishes `success`; logs complete |
| E2E-10 Lost, no retry | Task running, `max_attempts` 1 | Kill the agent process permanently, leaving its container running | Node `offline`; task `failed` with `lost` after the grace; result row present |
| E2E-11 Lost, retry elsewhere | Two agents, task with `max_attempts` 2 running on node A | Cut node A beyond the grace | Task `queued` then runs on node B to `success`; `attempt` 2; events show `node_lost`; node A, when restored, stops its stale container |
| E2E-12 GPU routing (`gpu`) | One GPU agent and one non-GPU agent | Submit a GPU task | Placed on the GPU node; on a non-GPU-only cluster the task stays `queued` with `gpu_required` reasons |
| E2E-13 Scheduler capacity | One node with 2 allocatable cores | Submit three 1-core, 60-second tasks | Two run, one stays `queued` with `insufficient_cpu`; it is placed once one finishes |
| E2E-14 Restart resilience | Stack with active nodes and tasks | Restart coordinator, then flush Redis | No task or node lost; no false offline nodes |

## Traceability

| Acceptance criteria | Verified by |
|---------------------|-------------|
| AC-REG-01 to 05 | UT-NODE-01, UT-NODE-02, UT-NODE-03, UT-DTO-01, IT-API-02, IT-AG-01, E2E-01 |
| AC-HB-01 to 08 | UT-HB-01 to UT-HB-10, UT-NODE-06 to UT-NODE-08, UT-NODE-12, IT-REDIS-01 to 03, IT-AG-02, E2E-02 |
| AC-TASK-01 to 05 | UT-TASK-01 to UT-TASK-03, UT-DTO-02, IT-API-03 to IT-API-05, E2E-03 |
| AC-SCH-01 to 11 | UT-SCH-01 to UT-SCH-15, IT-DB-07, IT-DB-08, E2E-04, E2E-12, E2E-13 |
| AC-EXE-01 to 12 | UT-TASK-04 to UT-TASK-08, UT-TASK-11, UT-TASK-13, UT-TASK-14, UT-HB-09, UT-LOG-01 to UT-LOG-04, IT-AG-03 to IT-AG-05, IT-AG-11, IT-API-07, E2E-05 to E2E-08 |
| AC-FAIL-01 to 07 | UT-TASK-09, UT-TASK-10, IT-AG-06 to IT-AG-09, IT-API-08, E2E-09 to E2E-11, E2E-14 |
| AC-LOG-01 to 03 | UT-LOG-05 to UT-LOG-09, IT-DB-09, IT-DB-10 |
| AC-HLT-01 to 04 | IT-API-09, IT-API-10, IT-REDIS-03 |
| AC-AUTH-01 to 03 | IT-API-01, IT-API-07, UT-NODE-10 |
| AC-API-01 to 03 | UT-DTO-03 to UT-DTO-06, IT-API-06, IT-API-11, IT-API-12 |
| AC-STATE-01 to 02 | UT-NODE-09, UT-TASK-04, IT-DB-02, IT-DB-11, IT-DB-12 |
| AC-DB-01 to 02 | IT-DB-01 to IT-DB-06 |
