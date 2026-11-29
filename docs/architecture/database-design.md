# Database design

PostgreSQL 17, managed by Alembic. Revision `0001` creates the six tables below; revision `0002` adds `placement_history` and `scheduler_events`; revision `0003` extends `execution_results` (see the end of this page). The coordinator's
SQLAlchemy models map the same keys, constraints and relationships; the service-backed schema test
compares the migrated database with the models. See [migration operations](../api/coordinator.md).

## Conventions

| Topic | Rule |
|-------|------|
| Enumerations | `text` column plus `CHECK (col IN (...))`, values lowercase. Chosen over PostgreSQL `ENUM` because adding a value is a constraint change in a migration instead of an irreversible type change |
| Time | `timestamptz`, UTC, defaults `now()` |
| Keys | `uuid` (`gen_random_uuid()`, PostgreSQL 13+) for entities addressed through the API; `bigint GENERATED ALWAYS AS IDENTITY` for high-volume append-only tables |
| Units | In the column name: `_mib`, `_seconds`, `_percent` |
| Scope | `owner_scope text NOT NULL DEFAULT 'default'` on `nodes` and `tasks`. Child tables inherit the scope through their parent; it is not copied (DM-0014) |
| Names | Constraint and index names follow `pk_`, `fk_`, `uq_`, `ix_`, `ck_` + table + columns |
| Deletes | `ON DELETE CASCADE` from `tasks` to its children, `RESTRICT` for anything referencing `nodes` (nodes are not deleted in the MVP) |
| JSON | `jsonb` only for data that is never filtered or summed: `command`, `environment`, `placement`, `detail` |

## Entity-relationship diagram

```mermaid
erDiagram
    nodes {
        uuid id PK
        text owner_scope
        text machine_id
        text hostname
        inet ip_address
        text os_type
        text arch
        int cpu_cores
        bigint ram_total_mib
        bool gpu_present
        text gpu_model
        bool docker_available
        text status
        text token_hash
        timestamptz registered_at
        timestamptz last_seen_at
        timestamptz status_changed_at
    }
    heartbeats {
        bigint id PK
        uuid node_id FK
        numeric cpu_usage_percent
        numeric ram_usage_percent
        numeric gpu_usage_percent
        numeric disk_usage_percent
        timestamptz recorded_at
    }
    tasks {
        uuid id PK
        text owner_scope
        text name
        text image
        text status
        uuid assigned_node_id FK
        numeric req_cpu_cores
        bigint req_memory_mib
        bool req_gpu
        text req_os_type
        smallint attempt
        smallint run_count
        timestamptz created_at
        timestamptz started_at
        timestamptz completed_at
    }
    task_logs {
        bigint id PK
        uuid task_id FK
        smallint attempt
        bigint seq
        text level
        text stream
        text message
        timestamptz logged_at
        timestamptz received_at
    }
    execution_results {
        uuid id PK
        uuid task_id FK
        uuid node_id FK
        smallint attempt
        text termination_reason
        int exit_code
        bool success
        numeric duration_seconds
        text output_location
    }
    task_events {
        bigint id PK
        uuid task_id FK
        uuid node_id FK
        text from_status
        text to_status
        smallint attempt
        text reason
        jsonb detail
        timestamptz occurred_at
    }
    nodes ||--o{ heartbeats : "node_id"
    nodes ||--o{ tasks : "assigned_node_id"
    nodes ||--o{ execution_results : "node_id"
    nodes |o--o{ task_events : "node_id"
    tasks ||--o{ task_logs : "task_id"
    tasks ||--o| execution_results : "task_id"
    tasks ||--o{ task_events : "task_id"
```

`task_events` is the sixth table. It is added to the five required tables because the state machine,
placement explanations and node-loss handling need a durable history that the five do not provide
(DM-0018).

## Table: `nodes`

Cardinality: one node has many heartbeats, many tasks (over time), many results, many events.

| Column | Type | Null | Default | Constraint |
|--------|------|------|---------|------------|
| `id` | uuid | no | `gen_random_uuid()` | PK `pk_nodes` |
| `owner_scope` | text | no | `'default'` | `ck_nodes_owner_scope`: length 1..64 |
| `machine_id` | text | no | | length 8..128 |
| `hostname` | text | no | | length 1..253 |
| `ip_address` | inet | no | | |
| `os_type` | text | no | | in (`windows`,`linux`,`macos`) |
| `os_version` | text | yes | | length <= 128 |
| `arch` | text | no | | in (`x86_64`,`arm64`) |
| `cpu_cores` | integer | no | | `> 0` and `<= 4096` |
| `ram_total_mib` | bigint | no | | `> 0` |
| `gpu_present` | boolean | no | | |
| `gpu_model` | text | yes | | `ck_nodes_gpu_model`: `(gpu_present AND gpu_model IS NOT NULL) OR (NOT gpu_present AND gpu_model IS NULL)` |
| `docker_available` | boolean | no | | |
| `agent_version` | text | no | | |
| `status` | text | no | `'online'` | in (`online`,`busy`,`offline`) |
| `token_hash` | text | no | | SHA-256 hex, 64 chars |
| `registered_at` | timestamptz | no | `now()` | |
| `last_seen_at` | timestamptz | no | `now()` | |
| `status_changed_at` | timestamptz | no | `now()` | |
| `updated_at` | timestamptz | no | `now()` | |

| Index or constraint | Definition | Purpose |
|---------------------|------------|---------|
| `uq_nodes_owner_scope_machine_id` | unique (`owner_scope`, `machine_id`) | Registration upsert; one node per machine |
| `uq_nodes_token_hash` | unique (`token_hash`) | Token lookup |
| `ix_nodes_liveness` | (`last_seen_at`) where `status <> 'offline'` | Liveness sweeper |
| `ix_nodes_scope_status` | (`owner_scope`, `status`) | Listing and scheduler snapshot |

Foreign keys: none outgoing.

## Table: `heartbeats`

Append-only. Cardinality: many per node.

| Column | Type | Null | Constraint |
|--------|------|------|------------|
| `id` | bigint identity | no | PK `pk_heartbeats` |
| `node_id` | uuid | no | FK `fk_heartbeats_node_id` -> `nodes(id)` ON DELETE CASCADE |
| `cpu_usage_percent` | numeric(5,2) | no | 0 to 100 |
| `ram_usage_percent` | numeric(5,2) | no | 0 to 100 |
| `gpu_usage_percent` | numeric(5,2) | yes | 0 to 100 |
| `disk_usage_percent` | numeric(5,2) | no | 0 to 100 |
| `recorded_at` | timestamptz | no | default `now()` |

| Index | Definition | Purpose |
|-------|------------|---------|
| `ix_heartbeats_node_id_recorded_at` | (`node_id`, `recorded_at` DESC) | Latest sample and history per node |
| `ix_heartbeats_recorded_at` | (`recorded_at`) | Retention delete |

Sizing: one row per node per 30 s is 2 880 rows per node per day; 50 nodes for 7 days is about 1 million
rows. Time partitioning is deferred until measurements justify it (scalability path in the architecture
docs).

## Table: `tasks`

| Column | Type | Null | Default | Constraint |
|--------|------|------|---------|------------|
| `id` | uuid | no | `gen_random_uuid()` | PK `pk_tasks` |
| `owner_scope` | text | no | `'default'` | length 1..64 |
| `name` | text | no | | length 1..128 |
| `task_type` | text | no | `'container'` | in (`container`) |
| `image` | text | no | | length 1..255 |
| `command` | jsonb | yes | | `jsonb_typeof(command) = 'array'` |
| `environment` | jsonb | no | `'{}'` | `jsonb_typeof = 'object'` |
| `req_cpu_cores` | numeric(7,2) | no | | `> 0` |
| `req_memory_mib` | bigint | no | | `> 0` |
| `req_gpu` | boolean | no | `false` | |
| `req_gpu_model` | text | yes | | `req_gpu OR req_gpu_model IS NULL` |
| `req_os_type` | text | yes | | null or in (`windows`,`linux`,`macos`) |
| `timeout_seconds` | integer | no | | 1 to 86 400 |
| `max_attempts` | smallint | no | `1` | 1 to 5 |
| `priority` | smallint | no | `0` | 0 to 100, higher is scheduled first (`ck_tasks_priority`, revision `0004`) |
| `attempt` | smallint | no | `0` | `>= 0` |
| `run_count` | smallint | no | `0` | `0 <= run_count <= attempt` |
| `status` | text | no | `'created'` | in (`created`,`queued`,`assigned`,`running`,`success`,`failed`) |
| `status_reason` | text | yes | | |
| `status_changed_at` | timestamptz | no | `now()` | |
| `assigned_node_id` | uuid | yes | | FK `fk_tasks_assigned_node_id` -> `nodes(id)` ON DELETE RESTRICT |
| `placement` | jsonb | yes | | Last placement decision |
| `idempotency_key` | text | yes | | length <= 128 |
| `idempotency_hash` | text | yes | | SHA-256 of the canonical request; non-null iff key non-null |
| `log_entry_count` | integer | no | `0` | `>= 0` |
| `log_byte_count` | bigint | no | `0` | `>= 0` |
| `log_truncated` | boolean | no | `false` | |
| `created_at` | timestamptz | no | `now()` | |
| `started_at` | timestamptz | yes | | |
| `completed_at` | timestamptz | yes | | |
| `updated_at` | timestamptz | no | `now()` | |

State-consistency check constraints:

| Name | Rule |
|------|------|
| `ck_tasks_active_has_node` | `status NOT IN ('assigned','running') OR assigned_node_id IS NOT NULL` |
| `ck_tasks_waiting_has_no_node` | `status NOT IN ('created','queued') OR assigned_node_id IS NULL` |
| `ck_tasks_completed_at` | `(status IN ('success','failed')) = (completed_at IS NOT NULL)` |
| `ck_tasks_success_started` | `status <> 'success' OR started_at IS NOT NULL` |
| `ck_tasks_assigned_attempt` | `status NOT IN ('assigned','running','success') OR attempt >= 1` |

| Index | Definition | Purpose |
|-------|------------|---------|
| `ix_tasks_queue` | (`priority` DESC, `created_at`, `id`) where `status IN ('created','queued')` | Scheduler queue scan: priority first, then FIFO (revision `0004`) |
| `ix_tasks_active_node` | (`assigned_node_id`) where `status IN ('assigned','running')` | Reserved-resource sums, node-loss handling |
| `ix_tasks_active_changed` | (`status_changed_at`) where `status IN ('assigned','running')` | Assignment-timeout and run-timeout sweeps |
| `ix_tasks_scope_created` | (`owner_scope`, `created_at` DESC, `id` DESC) | Keyset-paginated listing |
| `ix_tasks_scope_status_created` | (`owner_scope`, `status`, `created_at` DESC, `id` DESC) | Listing filtered by status |
| `uq_tasks_scope_idempotency_key` | unique (`owner_scope`, `idempotency_key`) where `idempotency_key IS NOT NULL` | Safe retries |

Cardinality: a task has zero or one assigned node, many logs, zero or one result, many events.

## Table: `task_logs`

| Column | Type | Null | Constraint |
|--------|------|------|------------|
| `id` | bigint identity | no | PK `pk_task_logs` |
| `task_id` | uuid | no | FK `fk_task_logs_task_id` -> `tasks(id)` ON DELETE CASCADE |
| `attempt` | smallint | no | `>= 1` |
| `seq` | bigint | no | `>= 0`; assigned by the agent, monotonic per attempt |
| `level` | text | no | in (`debug`,`info`,`warning`,`error`) |
| `stream` | text | no | in (`stdout`,`stderr`,`system`) |
| `message` | text | no | `octet_length(message) <= 8192` |
| `logged_at` | timestamptz | no | Agent time |
| `received_at` | timestamptz | no | default `now()` |

| Index | Definition | Purpose |
|-------|------------|---------|
| `uq_task_logs_task_id_attempt_seq` | unique (`task_id`, `attempt`, `seq`) | Idempotent insert (`ON CONFLICT DO NOTHING`) and ordered paging |
| `ix_task_logs_received_at` | (`received_at`) | Retention delete |

## Table: `execution_results`

| Column | Type | Null | Constraint |
|--------|------|------|------------|
| `id` | uuid | no | PK `pk_execution_results`, default `gen_random_uuid()` |
| `task_id` | uuid | no | FK `fk_execution_results_task_id` -> `tasks(id)` ON DELETE CASCADE; unique `uq_execution_results_task_id` |
| `node_id` | uuid | no | FK `fk_execution_results_node_id` -> `nodes(id)` ON DELETE RESTRICT |
| `attempt` | smallint | no | `>= 1` |
| `termination_reason` | text | no | in (`exited`,`oom_killed`,`timeout`,`image_pull_failed`,`start_failed`,`lost`) |
| `exit_code` | integer | yes | |
| `success` | boolean | no | |
| `duration_seconds` | numeric(12,3) | yes | `>= 0` |
| `error_message` | text | yes | `octet_length <= 2048` |
| `output_location` | text | no | |
| `created_at` | timestamptz | no | default `now()` |

| Check | Rule |
|-------|------|
| `ck_execution_results_success` | `success = (termination_reason = 'exited' AND exit_code = 0)` |
| `ck_execution_results_exit_code` | `termination_reason <> 'exited' OR exit_code IS NOT NULL` |

## Table: `task_events`

Append-only audit of every task transition.

| Column | Type | Null | Constraint |
|--------|------|------|------------|
| `id` | bigint identity | no | PK `pk_task_events` |
| `task_id` | uuid | no | FK `fk_task_events_task_id` -> `tasks(id)` ON DELETE CASCADE |
| `node_id` | uuid | yes | FK `fk_task_events_node_id` -> `nodes(id)` ON DELETE RESTRICT |
| `from_status` | text | yes | Null for the first event |
| `to_status` | text | no | Same value set as `tasks.status` |
| `attempt` | smallint | no | `>= 0` |
| `reason` | text | yes | Event reason code (see state machines) |
| `detail` | jsonb | yes | For `placed`: the placement decision snapshot |
| `occurred_at` | timestamptz | no | default `now()` |

Index: `ix_task_events_task_id_occurred_at` (`task_id`, `occurred_at`, `id`).

## Transactional rules

| Operation | Isolation and locking |
|-----------|-----------------------|
| Every state transition | One transaction: conditional `UPDATE` of `status` (compare-and-set) plus `task_events` insert; zero rows updated means the transition lost a race and is reported as a conflict |
| Placement commit | `SELECT ... FROM nodes WHERE id = :id FOR UPDATE`, recompute reserved resources from `tasks` in the same transaction, then compare-and-set `queued -> assigned` and update the node's `status` |
| Node status maintenance | Performed in the same transaction as the task transition that causes it (shared unit of work, DM-0022) |
| Log insert | `INSERT ... ON CONFLICT (task_id, attempt, seq) DO NOTHING`; the count and byte tally on `tasks` are updated by the number of rows actually inserted, in the same transaction |
| Registration | `INSERT ... ON CONFLICT (owner_scope, machine_id) DO UPDATE` |

Default isolation is `READ COMMITTED`; correctness relies on row locks and compare-and-set, not on
higher isolation levels.

## Reserved-resource query (design)

For a node, reserved CPU is the sum of `req_cpu_cores` and reserved memory the sum of `req_memory_mib`
over tasks where `assigned_node_id = node.id AND status IN ('assigned','running')`, served by
`ix_tasks_active_node`. GPU is reserved when any such task has `req_gpu`.

## Retention

| Data | Rule | Mechanism |
|------|------|-----------|
| `heartbeats` | Delete where `recorded_at` older than 7 days | Janitor, hourly, batched deletes |
| `task_logs` | Delete where `received_at` older than 14 days | Janitor |
| Terminal `tasks` | Delete where `completed_at` older than 90 days; cascades to logs, result, events | Janitor |

Defaults are configuration (see [system design](system-design.md#configuration-parameters)).

## Migration plan

1. One baseline migration creates the six tables, constraints and indexes above.
2. It is tested on an empty PostgreSQL: upgrade, downgrade to base, upgrade again.
3. Later changes are additive migrations; destructive changes need a decision record.

## Revision `0002`: scheduler tables (DM-0033, DM-0037)

Additive; no existing table changes. Downgrade drops both tables.

### `placement_history`

One row per stored scheduling decision, with the full explanation as JSONB.

| Column | Notes |
|--------|-------|
| `id` UUID PK | Decision id, also logged |
| `task_id` FK `tasks` (cascade) | |
| `node_id` FK `nodes` (set null), `node_hostname` | Selected node; null when unschedulable |
| `attempt` | Task attempt at decision time |
| `outcome`, `trigger` | `placed`/`unschedulable`; `schedule`/`reschedule` (check constraints) |
| `score` NUMERIC(5,2) | 0 to 100 |
| `strategy`, `reason`, `candidate_count`, `scheduler_version` | |
| `explanation` JSONB | Must be an object |
| `decided_at` | |

| Index | Serves |
|-------|--------|
| `ix_placement_history_task (task_id, decided_at DESC, id DESC)` | `GET /scheduler/explanations/{task_id}` and `?task_id=` history |
| `ix_placement_history_decided (decided_at DESC, id DESC)` | Unfiltered history pagination (keyset) |
| `ix_placement_history_node (node_id, decided_at DESC, id DESC) WHERE node_id IS NOT NULL` | `?node_id=` history; partial because unschedulable rows have no node |

### `scheduler_events`

Notable facts: `placement_selected`, `placement_failed`, `failover_triggered`, `task_reassigned`
(`event_type` check constraint), with `task_id`, `node_id`, `detail` JSONB and `occurred_at`.

| Index | Serves |
|-------|--------|
| `ix_scheduler_events_task (task_id, occurred_at DESC) WHERE task_id IS NOT NULL` | Per-task timeline |
| `ix_scheduler_events_failover_node (node_id, occurred_at DESC) WHERE event_type = 'failover_triggered' AND node_id IS NOT NULL` | Exclusion window and recent-failure counts; tiny because failovers are rare |
| `ix_scheduler_events_occurred (occurred_at)` | Retention deletes |

Retention for both tables follows the owning task (cascade). A dedicated janitor rule is a follow-up.

## Revision `0003`: execution results (DM-0039)

Additive and nullable; results written by older agents keep every new column empty.

| Column of `execution_results` | Meaning |
|-------------------------------|---------|
| `failure_category` | `image_pull`, `container_startup`, `execution`, `timeout`, `oom`, `node`, `communication` (check constraint) |
| `retryable`, `recovery` | the agent's retry advice and recommendation (stored, not acted on) |
| `output_bytes` | bytes of output the agent captured (check `>= 0`) |
| `container_metadata` JSONB | runtime, container and image ids, OOM flag, pull and start seconds, peak memory, applied limits, lifecycle timeline (must be an object) |
| `placement_id` FK `placement_history` (set null) | the placement decision for this task on this node, resolved when the result is stored |

Index `ix_execution_results_placement (placement_id) WHERE placement_id IS NOT NULL`: the foreign key's
ON DELETE SET NULL must find referencing results when a task's history is deleted; partial because most rows
may have no association. Downgrade drops the columns, constraints and index.

