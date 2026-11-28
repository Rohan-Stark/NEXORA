# Scalability analysis

Targets are design envelopes used to reject unsuitable designs, not performance claims. Real numbers come
from `benchmarks/` once code exists.

## Design envelope

| Dimension | MVP | Stretch (design must not preclude) |
|-----------|-----|------------------------------------|
| Nodes | 1 to 50 | Hundreds to low thousands |
| Concurrent tasks | Hundreds | Tens of thousands |
| Heartbeat rate | One per node every few seconds | Same, with jitter |
| Log volume | Bounded per task with explicit truncation | Tiered retention |
| Coordinator instances | 1 | Active-passive, then active-active for stateless API |

## Where load concentrates

| Hot spot | Cause | Approach |
|----------|-------|----------|
| Heartbeats | N nodes at rate r give N × r writes per second | Heartbeats update Redis liveness, not PostgreSQL rows; PostgreSQL records only state transitions |
| Scheduling | Filter is O(N) per task | Pre-filter by indexed hard constraints; evaluate in batches; sample large candidate sets as Kubernetes does |
| Log ingestion | Unbounded stream volume | Bounded buffers, backpressure, per-task caps, batched writes |
| Dashboard fan-out | Many viewers polling | Query caching via TanStack Query; server-side push considered in Phase 1 |

## Scaling path

1. **Single coordinator process, vertical.** Async I/O and connection pooling.
2. **Stateless API replicas** behind a proxy once state is only in PostgreSQL and Redis.
3. **Scheduler leadership:** exactly one active scheduler, elected with a PostgreSQL advisory lock;
   avoids split-brain placements without a consensus system.
4. **Extract scheduler or log ingestion** as separate processes if profiling shows contention (DM-0012).
5. **PostgreSQL:** read replicas for dashboard queries; partition high-volume tables by time.

## Why not Raft or etcd now

Nomad and Kubernetes embed consensus to avoid an external single point of failure. Nexora already depends
on PostgreSQL for durability; a second consensus layer would add operational cost without benefit at
the MVP envelope. Revisit when high availability of the control plane is required.

## Bottleneck checklist for every design review

State the dominant cost per operation, its growth in nodes and tasks, and what breaks first.
