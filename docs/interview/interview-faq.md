# Interview FAQ

Answers are written to be spoken in under a minute and to survive a follow-up. Numbers are from the
[benchmark reports](../testing/benchmark-reports.md); where something was not measured, the answer says so.

## Technology choices

**Why FastAPI?** Typed request and response models double as validation and the OpenAPI contract; async fits a service that
mostly waits on PostgreSQL and many slow agents; and Python is the language the platform's agent also needs, so one codebase
shares enums and conventions. The cost is per-request overhead: one process tops out at about 65-79 heartbeats per second here.

**Why PostgreSQL?** The platform's correctness is transactional: assigning a task, reserving resources and recording the
explanation must commit together; attempts need uniqueness constraints; log writes need idempotency (`attempt`, `seq`). It
also gave me leader election (an advisory lock), partial indexes, keyset pagination and forward-only migrations without
adding another system.

**Why Redis, and why only a cache?** The latest heartbeat per node is read constantly and loses meaning in seconds, so it
belongs in memory with a TTL. Making it the source of truth would add a second durable store to reason about. Because it is
disposable, Redis loss is a degraded mode, not an outage; a fault-injection test starts a whole cluster against a dead Redis
and runs a task.

**Why Docker for execution?** Isolation and reproducibility on three operating systems, with resource limits and a hardened
default (no network, read-only, non-root, capabilities dropped). The price is that Docker must exist on every node and the
daemon is root-equivalent. I would move to rootless Docker or gVisor for hostile workloads. One honest caveat: the
development machine had no Docker, so container tests were skipped there and the platform was exercised with the local engine.

**Why Tailscale?** Heterogeneous machines at home and work sit behind NAT. Tailscale gives encrypted, authenticated
connectivity without building a VPN or exposing ports, and it is outside the application. The application itself speaks
plain HTTP, which is a deliberate dependency on that network and is stated in the security review.

**Why a coordinator-agent model?** One place makes scheduling decisions with a global view, and agents stay simple and only
dial out, so there is nothing to open on a laptop. The alternative (peer-to-peer or push to nodes) needs discovery and
inbound access. The tradeoff is a single coordinator and work delivery at heartbeat granularity.

**Why not Kubernetes?** Kubernetes assumes uniform, mostly Linux nodes, a control plane to operate, and cloud-style
networking. My nodes are a Windows laptop, a Mac and a GPU box that come and go. I also wanted the scheduler to be small
enough to explain and test end to end. If the fleet were homogeneous Linux, I would use Kubernetes or Nomad and not build this.

## Scaling and performance

**How would you scale to 1000 nodes?** Measure first: heartbeats are the first limit (flat at about 65-79 req/s on a loaded
4-core laptop, about 350 nodes at a 5-second interval). Then in order: (1) make the heartbeat path Redis-first, taking the
PostgreSQL row lock only when the reported task list changed, (2) run several API workers while keeping one scheduler
leader, (3) lengthen the heartbeat interval for idle nodes, adaptively, (4) cache the cluster summary for a second, (5) move
logs and metrics history out of PostgreSQL. At 1000 nodes and 15 s average interval the load is about 67 req/s, within the
measured ceiling even before those changes, but with no headroom.

**How would you improve the scheduler?** The algorithm is not the problem (60-80 microseconds per node). The cost is the
commit around each decision: about 10 ms and serial, 10-12 placements per second, dropping to about 4 per second behind a
5 000-task backlog (not yet profiled, so profile first). Then batch commits, skip repeated unschedulable requests by
equivalence class, add priority aging to prevent starvation, and consider bin-packing or preemption only with evidence.

**How would you implement high availability?** Run several coordinators behind a load balancer: the API is stateless apart
from PostgreSQL and Redis, and the scheduler already uses an advisory lock so only one schedules. Then PostgreSQL needs
replication with automatic failover and Redis can be a replica set or simply recreated. Agents already retry and
reconnect. The hard part is a partition: add node-side self-fencing (stop work after N missed acknowledgements) or
leases, because attempt numbers stop a duplicate's *report* but not its *work*.

**What did the benchmarks show?** Registration 59 req/s steady, 100 % success up to 500 nodes. Heartbeats flat at 65-79 req/s
with zero failures at 100, 1 000 and 5 000: slower, never broken. Placement about 10 tasks/s. Execution 100 % success at
10, 25 and 50 concurrent tasks, but start latency grows from 0.6 s to 10 s with two agents. A mixed 200-node load saturated the
coordinator without failures. All on a 4 GiB laptop sharing cores with the load generator, so treat them as lower bounds.

## Failure scenarios

**What happens when a node dies mid-task?** Its heartbeats stop; after the failover timeout the coordinator marks it lost,
returns an `assigned` task to the queue at once and a `running` task after a grace period, records `failover_triggered`,
and excludes that node for the task for five minutes. The scheduler places it again. If the dead node returns and reports,
the old attempt number is rejected (`STALE_ATTEMPT`). Tested by killing an agent process during a task.

**What if the coordinator dies?** Agents keep running tasks, queue results and logs durably, and retry with backoff;
after the coordinator returns they re-register with the same identity and deliver everything in order. Tested for an idle
agent and for a result that finished during a blackholed network. An outage longer than the failover timeouts is not tested.

**What if Redis dies?** Degraded: health says so, live metrics fall back to the persisted samples, everything else works
(tested with a whole cluster on an unreachable Redis).

**What if Docker fails on a node?** The node stays online, reports Docker unavailable, and the scheduler stops placing
container tasks on it. A task already placed fails with a recorded category and message rather than hanging (tested).

**Can a task run twice?** Yes, at least once: during a partition the old run may continue while the new one starts. Reports
are fenced by attempt number, so the result is counted once, but side effects are not undone. Tasks should be idempotent.

## Security

**Is it secure?** For a private network, reasonably: node tokens are hashed and compared in constant time, the join and
operator tokens are separate, secrets are redacted in logs, containers are hardened, and the dashboard's server-side proxy
keeps the operator token away from the browser and rejects cross-site writes. It is **not** safe on the open internet:
no user accounts, static shared tokens, no TLS in the app, no rate limiting. The nine findings and their status are in the
[security review](../security-review.md); the dashboard CSRF gap was found and fixed during final hardening.

**What is the biggest security risk?** Arbitrary code execution is the product. A malicious task in a container is bounded by
the hardening, but the Docker daemon is root-equivalent and the image allow-list is the control. The second is the lack of
operator authentication on the dashboard.

## Design and process

**What would you do differently?** Make the heartbeat path cheap from the start, add authentication before the dashboard,
decide the node-identity override before writing multi-agent tests (several agents on one PC are one node because identity
comes from the OS machine id), and run container tests in CI on a Docker host from day one.

**What was the hardest bug?** Concurrency in tests: a blocking call inside an async test froze the in-process coordinator,
making agents time out on their last heartbeat. The fix (a thread for blocking calls) is mundane; finding it needed
reading the agent's log next to the coordinator's.

**How do you know it works?** Layers: unit tests for the pure engine and the state machines, integration tests against real
PostgreSQL and Redis, an end-to-end suite that boots uvicorn and real agent processes (registration, heartbeats,
scheduling, execution, failover, multi-node, full workflow), fault injection, dashboard component and Playwright tests, and
benchmarks. Coverage gate 85 %. What it does not prove: real Docker, real GPUs, real multi-machine networks, and long soak.

**What is next?** Authentication and per-node credentials, high availability, a metrics endpoint and tracing, tags and
labels, an artefact store. See the [roadmap](../product/roadmap.md).
