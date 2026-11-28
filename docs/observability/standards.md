# Observability standards

Owner: Platform Engineer. Applies to coordinator and agent. The dashboard follows the same correlation
rules.

## Structured logging (structlog)

- Output: one JSON object per line on stdout. No log files managed by the application.
- Required fields on every record:

| Field | Meaning |
|-------|---------|
| `timestamp` | UTC, ISO 8601 with milliseconds |
| `level` | `debug`, `info`, `warning`, `error`, `critical` |
| `event` | Event name `<domain>.<action>` (see naming conventions) |
| `service` | `coordinator` or `agent` |
| `version` | Release version |
| `correlation_id` | Identifier that follows a request or task across components |

- Context fields when known: `node_id`, `task_id`, `execution_id`, `placement_id`.
- Messages are events plus fields. Do not interpolate values into the event name.
- Levels: `error` means an operation failed and needs attention; `warning` means degraded but handled;
  `info` records state transitions and lifecycle; `debug` is off by default.
- Never log secrets, tokens, environment dumps or task payload contents. Redact by key name at the
  logger configuration level as a safety net.
- Log exceptions with type, message and traceback once, at the point of handling; do not log and re-raise.

## Correlation

A `correlation_id` is created at the edge (dashboard request, agent action) if absent and propagated through
every call and message. Task executions carry their identifiers into container labels and log streams.

## Metrics

- Naming: `nexora_<component>_<name>_<unit>` with base units (`seconds`, `bytes`, `total`).
- Types: counters for events, gauges for current state, histograms for durations.
- Labels have bounded cardinality: never use task, execution or correlation identifiers as labels.
- Baseline signals: node counts by state, heartbeat age, scheduling duration and outcome, task counts
  by state, execution duration, log ingestion rate and drops, database pool usage.
- Storage and visualization: **not decided** (R-06). A decision record is required before the
  observability phase; the choice must respect the locked stack (DM-0003).

## Health

Coordinator and agent must distinguish liveness (process responsive) from readiness (dependencies
reachable: PostgreSQL, Redis, Docker). Endpoint and message shapes are defined with the contracts in
Phase 1.

## Pipeline pattern

Log and metric ingestion follows a receive, process (batch, bound, redact), store pattern with bounded
buffers and explicit, counted drops, as observed in the OpenTelemetry Collector.

## Retention

Per-task log caps and retention periods are configuration with documented defaults, set in Phase 1.
