# Technical decisions

The decisions an interviewer is most likely to probe, each with the alternatives rejected and the price paid. The full
ledger with context and future impact is [DECISIONS.md](../decisions/index.md); IDs are given so you can open the record.

## Stack reasoning

| Choice | Why | Rejected | Price paid |
|--------|-----|----------|------------|
| **Coordinator-agent, agents dial out** (DM-0010, DM-0013) | Works through NAT and firewalls; no inbound ports; one trust boundary to defend | Push over per-node addresses; a mesh | Work is delivered at heartbeat granularity (latency up to one interval) |
| **FastAPI + async SQLAlchemy** (DM-0003) | Typed contracts, validation and OpenAPI for free; async fits many slow clients; the team's strongest language | Flask; Go; a gRPC service | Python's per-request overhead caps one process (see the benchmarks) |
| **PostgreSQL as the source of truth** (DM-0011) | Transactions, constraints, advisory locks (leader election for free), partial indexes, keyset pagination | A document store; SQLite; etcd | A relational schema to migrate; heartbeats cost a transaction |
| **Redis for live state only** (DM-0011, DM-0017) | Cheap latest-heartbeat reads and TTL-based liveness; losing it loses nothing | Everything in PostgreSQL; Redis as primary | One more service; degraded mode when it is down |
| **Docker for execution** (DM-0038..0044) | Isolation, reproducible environments, resource limits, a hardened default | Bare processes; VMs; Firecracker | Needs Docker on every node; the daemon is root-equivalent |
| **Tailscale as the network** | Encrypted, authenticated, NAT-traversing connectivity between unlike machines without building a VPN | Public endpoints with TLS and auth; a custom relay | A dependency outside the project; the app itself has no TLS |
| **Next.js, TanStack Query, Zod** (DM-0047/0048) | Server-side token proxy, typed validated data layer, accessible component set | A static SPA calling the API; server-rendered pages | Polling instead of push |
| **Explainable scheduler, not learned** (DM-0019, DM-0033, DM-0035) | Every decision is reproducible and shown; small enough to reason about | Bin-packing solver; ML placement | Weights are hand-set; no global optimisation |

## Decisions that shaped correctness

- **Attempt numbers fence reports** (DM-0016). Every execution has an attempt; reports and logs carry it; the coordinator
  rejects a report for a superseded attempt. This is what makes failover safe without distributed consensus.
- **Reservations, not measurements, decide capacity** (DM-0019). Capacity is what the scheduler has promised
  (`reserved`), not what the node currently uses; measured load only breaks ties. Placement stays deterministic and a
  bursty node cannot be double-booked.
- **Idempotent submission** (DM-0021). An `Idempotency-Key` plus a canonical fingerprint makes retries safe.
- **Sampled persistence of heartbeats** (DM-0017). Redis holds the newest sample; PostgreSQL gets one per interval, so write
  load does not scale with heartbeat rate.
- **The scheduler is a leader-locked loop** (DM-0033), not an event bus: simple, observable, restart-safe. The cost is
  serial placement (see the scheduler benchmark).
- **Failover moves tasks, it does not guess** (DM-0036). `assigned` tasks move at once; `running` tasks only after a
  silence grace, and the retry budget is checked when the move commits.
- **Container runtime is required by default** (DM-0034, DM-0044): a node without Docker is not a candidate unless the operator opts
  out for development.
- **The browser never holds the token** (DM-0047): a server-side proxy with an allow-list and cross-site checks.

## Tradeoffs in one table

| Decision | You gain | You give up |
|----------|----------|-------------|
| Heartbeat-delivered work | No inbound ports | Up to one heartbeat of start latency |
| Single coordinator | Simplicity, no consensus | High availability (v2) |
| Strict priority | Predictability | Fairness (no aging) |
| Reservation-based capacity | Determinism | Using idle capacity that is reserved but unused |
| Logs stored in PostgreSQL (DM-0020) | One system, transactional | Throughput and long retention |
| Polling dashboard | Simplicity, robustness | Sub-second freshness |
| Static tokens | Easy start | Rotation and per-user identity |

## What I would do differently

Start the heartbeat path as a Redis-first fast path (the PostgreSQL transaction per heartbeat is the first limit); batch
placement commits; define the agent identity hook (machine id override) before writing the fleet tests; and add
authentication before the dashboard rather than after.
