# Observability checklist

Every stage of the platform must announce itself in a structured log line (JSON on stdout, one event per line, with
`service_name`, `level`, `timestamp` and, where they apply, `node_id`, `task_id`, `attempt` and `request_id`). Secrets are
redacted by both log pipelines before rendering. This checklist lists what must be observable, the event that
proves it, and how it is verified.

## Lifecycle events

| Stage | Event | Emitted by | Key fields | Exercised by |
|-------|-------|-----------|-----------|-------------|
| **Node started** | `agent.starting`, `agent.started` | agent | `node_id`, `state` | full-workflow e2e |
| Node registered | `node.registered` (`node.reregistered` on return) | coordinator | `node_id`, `hostname` | full-workflow e2e |
| Node registration accepted | `registration.succeeded` | agent | `heartbeat_interval_seconds`, cores, RAM, GPU, Docker | full-workflow e2e |
| Node status change | `node.status_changed`, agent `state.transition` | both | old and new status, reason | node-registration, heartbeat e2e |
| Task created | `task.created` | coordinator | `task_id`, name | scheduler-flow e2e |
| **Task placed** | `placement_selected` / `placement_failed` | coordinator | `task_id`, `node_id`, score, reason | scheduler-flow e2e |
| **Task started** | `task.accepted` (agent), `task.transitioned` assigned to running | agent, coordinator | `task_id`, `attempt`, `from_status`, `to_status` | full-workflow e2e |
| **Task completed** | `task.finished` (agent), `task.transitioned` running to success | agent, coordinator | `exit_code`, `duration_seconds`, `success` | full-workflow, execution-flow e2e |
| **Task failed** | `task.finished` with `success: false`, `task.transitioned` to failed | agent, coordinator | `exit_code`, `reason`, failure category | execution-flow e2e |
| Task timed out | `task.finished` with reason `timeout` | agent | `duration_seconds` | execution-flow e2e |
| **Failover triggered** | `failover_triggered` | coordinator | `task_id`, `node_id`, `cause`, `task_status` | failover-flow, full-workflow e2e |
| **Task recovered** | `task_reassigned`, `task.transitioned` running to queued then assigned elsewhere | coordinator | `task_id`, excluded node | full-workflow e2e |
| Agent recovered after restart | `runtime.restored` (log entries and reports re-queued) | agent | `log_entries`, `reports` | fault-injection e2e |
| Scheduler up | `scheduler_started` | coordinator | version, strategy, weights, intervals | startup log |

**What is asserted, and what is only exercised.** The whole-system test (`tests/e2e/full_workflow`) asserts that the
coordinator emitted `node.registered`, `task.transitioned` (queued to assigned, assigned to running, running to
success, and running back to queued after the crash) and `failover_triggered`, and that the agent emitted `agent.started`,
`registration.succeeded`, `task.accepted` and `task.finished`. Every other row names a scenario that triggers the event
but does not assert its presence; treat those as covered by behaviour, not by an event contract.

## Degraded and failure events

| Condition | Event | Emitted by | Exercised by |
|-----------|-------|-----------|-------------|
| Coordinator unreachable | `api.unreachable`, `api.timeout`, `heartbeat.retry`, `delivery.retry` | agent | fault-injection (coordinator outage, network) |
| Redis down | `startup.redis_unavailable`, `heartbeat.redis_unavailable` | coordinator | fault-injection (Redis down) |
| Dependency check failed | `health.check_failed`, `http.dependency_unavailable` | coordinator | fault-injection, health tests |
| Docker unavailable | `discovery.degraded`, `execution.docker_unavailable` | agent | fault-injection (Docker) |
| Scheduling cycle error | `scheduler_cycle_failed`, `placement_conflict` | coordinator | scheduler integration tests |
| Background worker error | `maintenance.failed` | coordinator | liveness tests |
| Log buffer overflow, dropped delivery | `logs.buffer_overflow`, `delivery.dropped_overflow` | agent | agent unit tests |
| Local state corrupt | `local_store.corrupt` | agent | state-store tests |
| Container cleanup trouble | `cleanup.remove_failed`, `container.kill_failed`, `execution.orphans_removed` | agent | execution-plane tests |

## Rules for new events

1. A state change, a decision, a retry and a failure each get one event; a loop iteration does not.
2. Names are lowercase `noun.verb` (older coordinator events use `snake_case`; do not rename, they are an interface).
3. Carry identifiers (`task_id`, `node_id`, `attempt`) as fields, never inside the message.
4. Never log a token, a join token or a task environment value; the redactor masks keys matching its sensitive pattern, but
   do not rely on it.
5. A warning means a human may need to look; an error means something is broken. Retried transient failures are warnings.

## What is not covered yet

No `/metrics` endpoint, no tracing, no log shipping and no alert rules; see the [architecture review](../architecture-review.md)
and the [standards](standards.md). The scheduler exposes counters at `GET /scheduler/metrics`, and `GET /health` reports
dependency state.
