# Architecture review

An honest end-of-v1 review of each component: what is strong, what is weak, and what comes next. Evidence is the
[benchmark reports](testing/benchmark-reports.md), the [security review](security-review.md) and the test suites; claims
that were not measured are marked as such.

## Summary

| Component | Verdict | Biggest strength | Biggest weakness |
|-----------|---------|------------------|------------------|
| Coordinator API | Solid | Typed contracts, consistent errors, idempotency | One process; a transaction per heartbeat |
| Scheduler | Solid, slow at depth | Deterministic and fully explained decisions | Serial commits; backlog throughput drops |
| Failover | Solid for crashes | Attempt fencing makes recovery safe | No consensus, so a partition can run a task twice until the old node notices |
| Agent | Solid | Resilient to every fault injected (outage, Redis loss, network, Docker loss) | Placement-to-start latency grows with concurrency |
| Execution plane | Strong design, least proven in practice | Hardened containers, guaranteed cleanup | Exercised against real Docker only in tests that this environment could not run |
| Dashboard | Solid | Server-side token, validated data, tested states | No authentication; polling |
| Data layer | Good | PostgreSQL as truth, Redis disposable | Logs and metrics in PostgreSQL will not scale far |
| Security | Adequate for a private network, not for the internet | Hashed tokens, hardened containers, CSRF checks | No user auth, no TLS in-app, static tokens |
| Observability | Good | Structured events at every stage | No metrics endpoint or tracing |

## Coordinator API

**Strengths.** FastAPI with Pydantic contracts and one error envelope (`SERVICE_UNAVAILABLE`, `STALE_ATTEMPT`,
`VALIDATION_ERROR`, and so on); idempotent submission; keyset pagination with signed cursors; every dependency failure
becomes a 503 rather than a stack trace. Memory is stable (about 100–140 MiB across every benchmark).

**Weaknesses.** One heartbeat is one PostgreSQL transaction with a row lock, which caps a single process at roughly
65–79 heartbeats per second on the test machine (about 350 nodes at the default interval). Aggregated reads
(`/cluster/summary`) cost 100–270 ms on a 6 000-task table and about a second at ten concurrent clients. `/health` is not
cached.

**Future.** Redis-first heartbeat path with a hash check before locking; several API workers; a one-second cache for the
summary and health reads; an overload response with `Retry-After`.

## Scheduler

**Strengths.** Pure placement engine (about 60–80 microseconds per node), stored explanation for every decision, strict
priority, reservation-based capacity so a bursty node is never double-booked, advisory-lock leadership.

**Weaknesses.** Placements commit one at a time (about 10 ms each, 10–12 tasks/s; 4 tasks/s behind a 5 000-task backlog,
cause not yet profiled). No aging, so sustained high-priority load starves low priority. Weights are hand-set. No
preemption, gang scheduling or topology awareness.

**Future.** Profile the backlog case first, then batch commits, equivalence-class skipping of repeated unschedulable
tasks, and priority aging. Keep the single-leader design.

## Failover

**Strengths.** Assigned tasks move at once; running tasks move after a grace period; attempts are numbered, so a late
report from a dead node is rejected (`STALE_ATTEMPT`); the failed node is excluded for a window; tested end to end by
killing an agent mid-task.

**Weaknesses.** Detection is heartbeat-based (45 s default offline, 40 s failover timeout), so recovery takes about a
minute. A network partition (as opposed to a crash) can let the old node keep running a task that is also running
elsewhere; the fence stops its report but not its work. Tasks must be safe to run twice.

**Future.** Tunable per-task failover policy, node-side self-fencing (stop work after N missed acknowledgements), and a
lease model once the coordinator is highly available.

## Agent

**Strengths.** Degrades instead of crashing (a failed probe becomes a status); durable ordered delivery queue so results
and logs survive an outage; single-instance lock; stable identity from the OS machine id; loopback-only health endpoint.
Passed fault injection for coordinator outage, Redis outage, Docker unavailability and network blackhole/reset.

**Weaknesses.** Work arrives only on heartbeat responses, so a task starts up to one interval after placement;
start latency grew from 0.6 s to 10 s as 10 to 50 tasks were handed to two agents (local engine, not profiled). On Windows
the state file has no explicit ACL (S-09). Identity depends on the machine id, so cloned machines collide.

**Future.** Concurrent launch within a heartbeat, adaptive heartbeat interval, ACL on Windows, an identity override.

## Execution plane

**Strengths.** One Docker seam; image allow-list and pull policy; containers run without network, read-only, as a
non-root user, with capabilities dropped and CPU, memory and PID limits; a watchdog, a timeout, guaranteed cleanup and
orphan sweeping; a seven-category failure taxonomy with retry advice.

**Weaknesses.** **The Docker engine has not been run against a real Docker daemon on the development machine** (none is
installed there); the container end-to-end tests exist (`tests/e2e/test_docker_e2e.py`) and are skipped when no daemon is
reachable, so container behaviour is covered only by the tests that do not need a daemon, and everything else was
validated through the local process engine. The Docker daemon is root-equivalent on the host. No GPU passthrough
validation. Task output is capped and held in PostgreSQL.

**Future.** Run the container suite in CI on a Docker runner, add gVisor or rootless Docker, GPU runtime support,
artefact storage.

## Dashboard

**Strengths.** The token never reaches the browser; every response is schema-validated; every state (loading, empty,
error, stale) is designed and tested; 99.7 % line coverage in component tests; accessibility checks; real end-to-end tests
against a production build and a live coordinator.

**Weaknesses.** No sign-in or roles; polling instead of push; page-load budgets are sensitive to a loaded host (one page
median misses its 500 ms budget in most full runs on the test machine, a different page each time).

**Future.** Authentication (OIDC), server-sent events for logs, a metrics-store-backed history.

## Data layer

**Strengths.** PostgreSQL is the single source of truth with constraints, partial indexes, forward-only migrations and a
schema-revision check at start; Redis can be flushed with no loss (verified by fault injection).

**Weaknesses.** Logs, metrics history and events all live in PostgreSQL; retention is capped per task but there is no
partitioning or archival. One database is a single point of failure.

**Future.** Time-series store for metrics, object storage for logs, a PostgreSQL replica with failover.

## Security

**Strengths.** Hashed node tokens with constant-time comparison, secrets as `SecretStr` and redacted in logs, a join
token separate from the operator token, hardened containers, same-origin proxy with an allow-list and cross-site request
checks (finding S-01, fixed in this phase).

**Weaknesses.** Static shared tokens; no TLS in the application (rely on Tailscale); no rate limiting; the audit trail is
the structured log. See the full [security review](security-review.md) for the nine findings and their status.

**Future.** Per-node credentials with rotation, OIDC for operators, audit log table, TLS, rate limits.

## Observability

**Strengths.** Every stage emits a structured event (`node.registered`, `task.transitioned`, `failover_triggered`, agent
`task.accepted`/`task.finished`, and so on) with node, task and request identifiers; the whole-system test asserts that the
started, completed and recovered (failover) events are emitted. Failed-task events are covered by the execution-flow
scenario but not asserted as an event contract. See the [checklist](observability/checklist.md).

**Weaknesses.** No Prometheus endpoint, no tracing, no alerting; the health page shows state but nothing pages anyone.

**Future.** `/metrics`, OpenTelemetry traces across agent and coordinator, alert rules.
