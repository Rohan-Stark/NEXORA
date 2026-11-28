# Architecture overview

Status: baseline for Phase 1 review. Items marked **(Phase 1)** are intentionally undecided here.
Principles DM-0010, DM-0011 and DM-0012 are `Proposed` until ratified.

## System context

```mermaid
flowchart LR
    Operator([Operator]) --> Dashboard
    Dashboard -->|HTTPS| Coordinator
    subgraph Control plane
        Coordinator
        PG[(PostgreSQL)]
        RD[(Redis)]
        Coordinator --- PG
        Coordinator --- RD
    end
    subgraph Nodes
        A1[Agent: Windows]
        A2[Agent: Linux]
        A3[Agent: macOS]
    end
    A1 -.->|outbound only| Coordinator
    A2 -.->|outbound only| Coordinator
    A3 -.->|outbound only| Coordinator
    A1 --> D1[(Docker)]
    A2 --> D2[(Docker)]
    A3 --> D3[(Docker)]
```

Nodes and the control plane are connected by a Tailscale overlay network installed on each host.

## Components

| Component | Responsibility | State it owns |
|-----------|----------------|---------------|
| Coordinator | Cluster membership, scheduling, task lifecycle, API for dashboard and agents, log ingestion | Authoritative cluster state in PostgreSQL |
| Agent | Measure node resources, heartbeat, execute tasks in Docker, stream logs and status | None authoritative; reconciles from coordinator and local Docker |
| Dashboard | Operator view of cluster, nodes, tasks, logs, monitoring | None; reads from coordinator |
| Shared | Contracts used by more than one component | n/a |
| PostgreSQL | Durable source of truth | All state whose loss changes outcomes |
| Redis | Liveness signals and short-lived fan-out | Rebuildable data only |

## Core flows (conceptual; messages defined in Phase 1)

1. **Join:** agent starts, authenticates, registers with the coordinator, reports measured resources.
2. **Liveness:** agent sends periodic heartbeats; coordinator derives node state from heartbeat recency
   with a grace period for sleeping or roaming devices.
3. **Submit:** operator submits a task with resource requirements and a container image to run.
4. **Place:** scheduler filters nodes by hard constraints, ranks the rest, commits a placement
   transactionally.
5. **Execute:** the agent that owns the placement receives the work over its own outbound connection,
   starts the container with limits, streams logs and reports status.
6. **Recover:** if a node is lost, tasks placed there are marked and rescheduled according to task
   policy; agent restart reconciles with local containers.

## Architecture principles

1. **Agent-initiated connectivity** (DM-0010): the coordinator never dials agents.
2. **PostgreSQL authoritative, Redis disposable** (DM-0011).
3. **Modular monolith coordinator** (DM-0012).
4. **Containers only:** tasks run in Docker; no host execution path.
5. **Measured, not declared:** resources are measured by the agent; capacity is never invented.
6. **Explainable decisions:** the scheduler records why a node was or was not chosen.
7. **Idempotent protocols:** registration, heartbeat, dispatch and status reports tolerate duplicates
   and retries.
8. **Everything observable:** structured logs with correlation identifiers across components
   (see [observability standards](../observability/standards.md)).

## Failure modes to design for in Phase 1

| Failure | Required property |
|---------|-------------------|
| Agent loses network | Reconnects with backoff; tasks continue or are reconciled per task policy |
| Node sleeps or powers off | Detected via heartbeat timeout; not treated as instant task failure without grace |
| Coordinator restarts | Rebuilds from PostgreSQL; agents re-register idempotently |
| Redis flushed | No task, node or placement lost (DM-0011) |
| Duplicate or reordered messages | Sequence numbers and idempotency keys make handling safe |
| Docker unavailable on node | Reported as a node condition; node is unschedulable for container work |
| Clock skew between nodes | Coordinator uses its own clock for liveness decisions |

## Security baseline

- No secrets in the repository; `.env` is ignored; Compose fails fast when secrets are unset.
- Backing services bind to loopback by default.
- No unauthenticated node registration or API access. Join and authentication model is defined in Phase 1.
- Task containers: non-root, no privileged mode, limited capabilities, resource limits, no Docker socket
  (see the execution skill).
- Transport confidentiality between hosts relies on Tailscale; the application layer must still
  authenticate (the overlay is not an authorization system).

## Deferred concerns, and what must not be precluded

| Concern | Constraint on current design |
|---------|------------------------------|
| Multi-tenancy | Entities carry an ownership scope from the first schema; no global-singleton assumptions |
| Marketplace | Node and task ownership are distinct concepts; resources may be offered by someone other than the submitter |
| AI orchestration | Scheduler and task model expose enough structure (requirements, labels, constraints) for an external planner to drive them through the public API |

## Phase 1 design documents

The items marked **(Phase 1)** above are now designed: [domain model](domain-model.md),
[database design](database-design.md), [state machines](state-machines.md), [system design](system-design.md),
[API contracts](api-contracts.md), [scheduler design](scheduler-design.md) and
[sequence diagrams](sequence-diagrams.md). They are pending approval at gate G1.

## Open questions (resolved in later phases)

Metrics storage and visualization; agent packaging and distribution; dashboard information architecture;
browser-level frontend testing.
