# API contracts

The Phase 2 coordinator implements these twelve operations. Its Pydantic DTOs generate the OpenAPI
document. See [coordinator operations](../api/coordinator.md) for configuration, verification and the
scope of this implementation. An agent and scheduler implementation are not included.

The ten endpoints required by the Phase 1 brief are kept exactly as specified. Two more are added
because DM-0013 (agent-initiated connectivity) leaves the agent no other way to report progress:
`POST /tasks/{id}/started` and `POST /tasks/{id}/result`. Task delivery needs no endpoint of its own: it rides on the
heartbeat response.

| # | Method and path | Caller | Auth |
|---|-----------------|--------|------|
| 1 | `POST /nodes/register` | Agent | Join token |
| 2 | `POST /nodes/heartbeat` | Agent | Node token |
| 3 | `GET /nodes` | Operator | Operator token |
| 4 | `GET /nodes/{id}` | Operator | Operator token |
| 5 | `POST /tasks` | Operator | Operator token |
| 6 | `GET /tasks` | Operator | Operator token |
| 7 | `GET /tasks/{id}` | Operator | Operator token |
| 8 | `POST /tasks/{id}/logs` | Agent | Node token |
| 9 | `GET /tasks/{id}/logs` | Operator | Operator token |
| 10 | `GET /health` | Anyone | None |
| 11 (added) | `POST /tasks/{id}/started` | Agent | Node token |
| 12 (added) | `POST /tasks/{id}/result` | Agent | Node token |

## Conventions (DM-0021)

| Topic | Rule |
|-------|------|
| Format | JSON, UTF-8, `Content-Type: application/json` |
| Versioning | None in the path. Pre-1.0 releases are lockstep (DM-0006); a breaking contract change bumps the minor version. API versioning is introduced with 1.0 |
| Auth | `Authorization: Bearer <token>` |
| Correlation | Optional request header `X-Correlation-Id` (1..64 chars `[A-Za-z0-9._-]`); generated if absent; echoed on every response and error |
| Identifiers | UUID strings, lowercase |
| Timestamps | ISO 8601 UTC with `Z`, millisecond precision |
| Enumerations | Lowercase `snake_case` strings (the brief's `ONLINE` is the value `online`) |
| Request strictness | Unknown fields in a request are rejected (`VALIDATION_ERROR`); clients must ignore unknown fields in responses |
| Numbers | Integers are JSON integers; no numeric strings |
| Pagination | Keyset: query `limit` (1..200, default 50) and `cursor` (opaque, signed); response `items` and `next_cursor` (null on the last page). Order is `created_at` descending then `id` descending for tasks, `registered_at` descending then `id` descending for nodes |
| Idempotency | `POST /tasks` accepts `Idempotency-Key` (1..128 chars). All agent reports are idempotent by (`task_id`, `attempt`) or (`attempt`, `seq`) |
| Body limits | 1 MiB default; 256 KiB for log batches |

### Error envelope

Data and validation errors use the envelope below. The readiness probe instead returns `HealthResponse` even when its HTTP status is 503.

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed",
    "details": [{"field": "required_resources.cpu_cores", "problem": "must be greater than 0"}],
    "correlation_id": "5b0c7d9e-..."
  }
}
```

`details` is optional and only used by `VALIDATION_ERROR` and `INVALID_STATE_TRANSITION` (`{"current_status": "..."}`).
Messages never contain stack traces, SQL or secrets.

### Error codes

| HTTP | Code | Meaning |
|------|------|---------|
| 400 | `MALFORMED_REQUEST` | Body is not valid JSON or not an object |
| 401 | `AUTHENTICATION_REQUIRED` | No `Authorization` header |
| 401 | `INVALID_TOKEN` | Token unknown, rotated or wrong kind for the endpoint |
| 403 | `FORBIDDEN` | Valid token, but the identity or ownership does not match |
| 404 | `NODE_NOT_FOUND` | |
| 404 | `TASK_NOT_FOUND` | |
| 409 | `INVALID_STATE_TRANSITION` | Report not legal for the task's current state |
| 409 | `STALE_ATTEMPT` | Report refers to an attempt that is not current |
| 409 | `IDEMPOTENCY_KEY_REUSED` | Same key with a different request body |
| 413 | `PAYLOAD_TOO_LARGE` | Body or batch exceeds limits |
| 422 | `VALIDATION_ERROR` | Schema or rule violation |
| 500 | `INTERNAL_ERROR` | Unexpected failure; details only in server logs |
| 503 | `SERVICE_UNAVAILABLE` | PostgreSQL unavailable |

Authentication failures never reveal whether a node or task exists.

## Shared DTOs

Types: `uuid`, `timestamp`, `int`, `number`, `string`, `bool`; `T?` means nullable; `[T]` is an array.

### `RequiredResources`

| Field | Type | Required | Rules |
|-------|------|----------|-------|
| `cpu_cores` | number | no, default 1.0 | > 0, <= 4096, at most 2 decimals |
| `memory_mib` | int | no, default 512 | 16 to 16 777 216 |
| `gpu` | bool | no, default false | |
| `gpu_model` | string? | no | 1..128; only when `gpu` is true |
| `os_type` | string? | no | `windows`, `linux`, `macos`; null means any |

### `MetricsSample`

| Field | Type | Notes |
|-------|------|-------|
| `cpu_usage_percent` | number | 0 to 100 |
| `ram_usage_percent` | number | 0 to 100 |
| `gpu_usage_percent` | number? | null when no GPU |
| `disk_usage_percent` | number | 0 to 100 |
| `recorded_at` | timestamp | Coordinator receipt time |

### `NodeAllocation`

| Field | Type | Notes |
|-------|------|-------|
| `reserved_cpu_cores` | number | Sum over `assigned` and `running` tasks |
| `reserved_memory_mib` | int | |
| `gpu_reserved` | bool | |
| `active_tasks` | int | |

### `NodeSummary`

| Field | Type |
|-------|------|
| `id` | uuid |
| `hostname` | string |
| `ip_address` | string |
| `os_type` | string |
| `cpu_cores` | int |
| `ram_total_mib` | int |
| `gpu_present` | bool |
| `gpu_model` | string? |
| `status` | `online` / `busy` / `offline` |
| `registered_at` | timestamp |
| `last_seen_at` | timestamp |
| `latest_metrics` | `MetricsSample`? |
| `allocation` | `NodeAllocation` |

### `NodeDetail`

`NodeSummary` plus:

| Field | Type |
|-------|------|
| `arch` | `x86_64` / `arm64` |
| `os_version` | string? |
| `agent_version` | string |
| `docker_available` | bool |
| `status_changed_at` | timestamp |
| `metrics_history` | [`MetricsSample`] (empty unless requested) |
| `active_task_ids` | [uuid] |

### `PlacementDecision`

As defined in [scheduler design](scheduler-design.md#outputs).

### `ExecutionResult`

| Field | Type |
|-------|------|
| `id` | uuid |
| `node_id` | uuid |
| `attempt` | int |
| `termination_reason` | `exited` / `oom_killed` / `timeout` / `image_pull_failed` / `start_failed` / `lost` |
| `exit_code` | int? |
| `success` | bool |
| `duration_seconds` | number? |
| `error_message` | string? |
| `output_location` | string |

### `TaskSummary`

| Field | Type |
|-------|------|
| `id` | uuid |
| `name` | string |
| `status` | `created` / `queued` / `assigned` / `running` / `success` / `failed` |
| `status_reason` | string? |
| `assigned_node_id` | uuid? |
| `created_at`, `started_at`, `completed_at` | timestamp (last two nullable) |

### `TaskDetail`

`TaskSummary` plus:

| Field | Type |
|-------|------|
| `task_type` | `container` |
| `image` | string |
| `command` | [string]? |
| `environment` | object of string to string |
| `required_resources` | `RequiredResources` (all fields present) |
| `timeout_seconds` | int |
| `max_attempts` | int |
| `attempt` | int |
| `run_count` | int |
| `placement` | `PlacementDecision`? |
| `result` | `ExecutionResult`? |
| `log_truncated` | bool |
| `events` | [`TaskEvent`] |

`TaskEvent`: `from_status` (string?), `to_status`, `attempt`, `node_id` (uuid?), `reason` (string?),
`occurred_at`.

## 1. `POST /nodes/register`

Auth: join token. Registers a node or re-registers an existing machine (DM-0014).

**Request `NodeRegisterRequest`**

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| `machine_id` | string | yes | 8..128 chars, printable ASCII, no whitespace |
| `hostname` | string | yes | 1..253 chars, `[A-Za-z0-9._-]` |
| `ip_address` | string | yes | Valid IPv4 or IPv6 literal |
| `os_type` | string | yes | `windows`, `linux`, `macos` |
| `os_version` | string | no | <= 128 chars |
| `arch` | string | yes | `x86_64`, `arm64` |
| `cpu_cores` | int | yes | 1..4096 |
| `ram_total_mib` | int | yes | >= 64 |
| `gpu_present` | bool | yes | |
| `gpu_model` | string? | conditional | Required (1..128 chars) iff `gpu_present`; must be null or absent otherwise |
| `docker_available` | bool | yes | |
| `agent_version` | string | yes | 1..64 chars |

**Response `NodeRegisterResponse`**, `201 Created` for a new node, `200 OK` for re-registration:

| Field | Type | Notes |
|-------|------|-------|
| `node` | `NodeDetail` | |
| `node_token` | string | Shown only here; the previous token (if any) is invalidated |
| `config` | `AgentConfig` | |
| `server_time` | timestamp | |

`AgentConfig`: `heartbeat_interval_seconds` (int), `offline_after_seconds` (int),
`log_batch_max_entries` (int), `log_batch_max_bytes` (int), `log_message_max_bytes` (int).

**Errors:** `401 AUTHENTICATION_REQUIRED`, `401 INVALID_TOKEN` (wrong token or a node/operator token),
`400 MALFORMED_REQUEST`, `422 VALIDATION_ERROR`, `503 SERVICE_UNAVAILABLE`.

## 2. `POST /nodes/heartbeat`

Auth: node token. Doubles as the work-delivery channel (DM-0013).

**Request `HeartbeatRequest`**

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| `node_id` | uuid | yes | Must equal the token's node, else `403 FORBIDDEN` |
| `session_id` | uuid | yes | Generated by the agent at each process start |
| `sequence` | int | yes | >= 0; increases by 1 per heartbeat within a session |
| `cpu_usage_percent` | number | yes | 0 to 100 |
| `ram_usage_percent` | number | yes | 0 to 100 |
| `gpu_usage_percent` | number? | no | 0 to 100; must be null or absent when the node has no GPU |
| `disk_usage_percent` | number | yes | 0 to 100 |
| `docker_available` | bool | yes | |
| `active_tasks` | [`{task_id: uuid, attempt: int}`] | yes | Tasks the agent is currently running or preparing; at most 1000 |

**Response `HeartbeatResponse`**, `200 OK`:

| Field | Type | Notes |
|-------|------|-------|
| `server_time` | timestamp | |
| `node_status` | `online` / `busy` | Never `offline`: a successful heartbeat revives the node |
| `heartbeat_interval_seconds` | int | The agent adopts changes |
| `assignments` | [`TaskAssignment`] | Tasks assigned to this node and not yet acknowledged; repeated until acknowledged |
| `stop_tasks` | [`StopOrder`] | Containers the agent must stop and remove |

`TaskAssignment`: `task_id`, `attempt`, `name`, `image`, `command` ([string]?), `environment`,
`required_resources`, `timeout_seconds`.
`StopOrder`: `task_id`, `attempt`, `reason` (`stale_attempt`, `finished`, `unknown_task`, `run_timeout`).

A heartbeat with a `sequence` that is not greater than the last accepted one in the same `session_id` is
answered normally but its metrics are ignored.

**Errors:** `401`, `403 FORBIDDEN`, `404 NODE_NOT_FOUND` (token valid but node row missing),
`422 VALIDATION_ERROR`, `503 SERVICE_UNAVAILABLE`.

## 3. `GET /nodes`

Auth: operator token.

**Query:** `status` (`online`, `busy`, `offline`; repeatable), `os_type`, `gpu_present` (bool), `limit`, `cursor`.
Unknown filter values: `422 VALIDATION_ERROR`.

**Response `200`:** `{ "items": [NodeSummary], "next_cursor": string? }`.

**Errors:** `401`, `422`, `503`.

## 4. `GET /nodes/{id}`

Auth: operator token.

**Path:** `id` is a UUID; malformed: `422 VALIDATION_ERROR`.
**Query:** `history_minutes` (int, 0 to 1440, default 0): include `metrics_history` for that window, as
persisted samples (30 s resolution) ordered oldest first, at most 2 880 entries.

**Response `200`:** `NodeDetail`.

**Errors:** `401`, `404 NODE_NOT_FOUND`, `422`, `503`.

## 5. `POST /tasks`

Auth: operator token. Optional header `Idempotency-Key`.

**Request `TaskCreateRequest`**

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| `name` | string | yes | 1..128 chars, no control characters |
| `task_type` | string | no, default `container` | `container` |
| `image` | string | yes | 1..255 chars; Docker reference syntax: lowercase repository path, optional `:tag` or `@sha256:<64 hex>`; no whitespace |
| `command` | [string]? | no | 0..64 items, each 1..4096 bytes; null or absent uses the image default; an empty array is rejected |
| `environment` | object | no, default `{}` | At most 64 entries; keys match `[A-Za-z_][A-Za-z0-9_]*`, length <= 128; values length <= 4096; keys starting with `NEXORA_` are reserved and rejected |
| `required_resources` | `RequiredResources` | no | Defaults apply per field |
| `timeout_seconds` | int | no, default 3600 | 1..86 400 |
| `max_attempts` | int | no, default 1 | 1..5 |
| `priority` | int | no, default 0 | 0..100; higher is scheduled first |

**Response `201 Created`:** `TaskDetail` (status `queued`; `created` is never observable). A repeated
request with the same `Idempotency-Key` and an identical body returns `200 OK` with the original task.

**Errors:** `401`, `409 IDEMPOTENCY_KEY_REUSED`, `413`, `422 VALIDATION_ERROR`, `503`.

A task that no current node can run is still accepted; it stays `queued` with the reason visible
(`status_reason`, `placement`).

## 6. `GET /tasks`

Auth: operator token.

**Query:** `status` (repeatable), `node_id` (uuid), `name` (exact), `created_after`, `created_before`
(timestamps), `limit`, `cursor`.

**Response `200`:** `{ "items": [TaskSummary], "next_cursor": string? }`.

**Errors:** `401`, `422`, `503`.

## 7. `GET /tasks/{id}`

Auth: operator token. **Response `200`:** `TaskDetail`.

**Errors:** `401`, `404 TASK_NOT_FOUND`, `422`, `503`.

## 8. `POST /tasks/{id}/logs`

Auth: node token. Idempotent per (`attempt`, `seq`).

**Request `LogBatchRequest`**

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| `attempt` | int | yes | >= 1 |
| `entries` | [`LogEntryIn`] | yes | 1..500 items; body <= 256 KiB |

`LogEntryIn`: `seq` (int >= 0, required; assigned by the agent, strictly increasing and unique across all
streams within the attempt, never reused for different content), `level` (`debug`/`info`/`warning`/`error`, required),
`stream` (`stdout`/`stderr`/`system`, required), `message` (string, 0..65 536 chars; stored truncated to
8 192 bytes with a trailing marker), `timestamp` (timestamp, required).

**Authorization rules (evaluated in order):**

1. The task must exist: else `404 TASK_NOT_FOUND`.
2. `attempt` must equal the task's current attempt and the task must still be assigned to the caller;
   if the attempt is older, or the task was requeued, `409 STALE_ATTEMPT`; if the current attempt belongs
   to another node, `403 FORBIDDEN`.
3. The task must be `assigned`, `running`, or terminal for no longer than `log_late_grace_seconds`;
   otherwise `409 INVALID_STATE_TRANSITION`.

**Response `200 LogBatchResponse`:** `accepted` (int), `duplicates` (int), `dropped` (int, rejected by
the cap), `truncated` (bool, the task's cap is reached; the agent should stop sending output).

**Errors:** `401`, `403`, `404`, `409`, `413`, `422`, `503`.

## 9. `GET /tasks/{id}/logs`

Auth: operator token.

**Query**

| Parameter | Type | Default | Rules |
|-----------|------|---------|-------|
| `attempt` | int | latest attempt with logs | >= 1 |
| `after_seq` | int | -1 | Return entries with `seq` greater than this |
| `limit` | int | 500 | 1..5000 |
| `min_level` | string | `debug` | `debug`, `info`, `warning`, `error` |
| `stream` | string | all | `stdout`, `stderr`, `system` |

**Response `200 LogPage`:** `task_id`, `attempt`, `entries` ([`{seq, level, stream, message, timestamp}`],
ordered by `seq`), `next_after_seq` (int; pass it back to continue; equals the input when there are no
entries), `truncated` (bool), `complete` (bool: the task is terminal and no more entries will arrive after
`log_late_grace_seconds`; clients may stop polling when `complete` is true and `entries` is empty).

**Errors:** `401`, `404 TASK_NOT_FOUND`, `422`, `503`.

## 10. `GET /health`

Auth: none. Query `probe` (`ready` default, or `live`).

| Probe | Behavior |
|-------|----------|
| `live` | `200` if the process responds; checks no dependency |
| `ready` | Checks PostgreSQL and Redis |

**Response `HealthResponse`:** `status` (`ok`, `degraded`, `unavailable`), `version`, `time`, `checks`
(`{postgres: "ok"|"error", redis: "ok"|"error"}`; omitted for `live`).

| Condition | `status` | HTTP |
|-----------|----------|------|
| Both dependencies ok | `ok` | 200 |
| Redis error, PostgreSQL ok | `degraded` | 200 |
| PostgreSQL error | `unavailable` | 503 |

No other information (no hostnames, no counts) is exposed.

## 11. `POST /tasks/{id}/started` (added)

Auth: node token. The agent calls this once the container is running.

**Request `TaskStartedRequest`:** `attempt` (int >= 1, required), `container_id` (string 1..128, required).

**Response `200`:** `{ "task_id": uuid, "status": "running" }`.

**Rules:** legal only from `assigned` with the current attempt and the caller as `assigned_node_id`. A repeat for
the same attempt while `running` returns `200`. Authorization and fencing rules as in endpoint 8.

**Errors:** `401`, `403`, `404`, `409 INVALID_STATE_TRANSITION`, `409 STALE_ATTEMPT`, `422`, `503`.

## 12. `POST /tasks/{id}/result` (added)

Auth: node token. The agent reports the final outcome of an attempt.

**Request `TaskResultRequest`**

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| `attempt` | int | yes | >= 1 |
| `termination_reason` | string | yes | `exited`, `oom_killed`, `timeout`, `image_pull_failed`, `start_failed` (`lost` is coordinator-only and rejected here) |
| `exit_code` | int? | conditional | Required iff `exited`; optional for `oom_killed` and `timeout` |
| `duration_seconds` | number? | conditional | >= 0; required unless `image_pull_failed` or `start_failed` |
| `error_message` | string? | no | <= 2048 bytes |

**Response `200`:** `{ "task_id": uuid, "status": "success" | "failed" }`.

**Rules:** `image_pull_failed` and `start_failed` are legal from `assigned` or `running`; every other reason
only from `running`. `exited` with `exit_code = 0` yields `success`; everything else yields `failed`. The
coordinator creates the `ExecutionResult` with `output_location = /tasks/{id}/logs`. A repeat of the
accepted result for the same attempt returns `200`; a different result after completion is
`409 INVALID_STATE_TRANSITION`. Fencing rules as in endpoint 8.

**Errors:** `401`, `403`, `404`, `409`, `422`, `503`.

## Deferred contract surface

Task cancellation, node removal or drain, cluster summary, label and architecture constraints, API
versioning. Each needs a design review before it is added.
