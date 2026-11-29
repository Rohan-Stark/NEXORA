# Scheduler performance

Tasks are submitted through `POST /tasks` (50 in flight) to a cluster of 100 live nodes while the real scheduling loop runs (interval 0.5 s, batch 500). Queue-to-placement is `placement_history.decided_at - tasks.created_at` for each task. The algorithm alone, without database, is in [scheduler-algorithm.md](scheduler-algorithm.md).

**Environment:** Windows 2025Server (AMD64), 4 logical CPUs, 4.0 GiB RAM (0.15 GiB free at start), Python 3.12.16. Load generator and coordinator share this machine. Coordinator: one `python -m nexora_coordinator` process (uvicorn, one worker) with real PostgreSQL and Redis on the same machine.

Raw data: [`scheduling.json`](scheduling.json). Reproduce: `python benchmarks/system_benchmarks.py scheduling`.

## Metrics

| tasks | nodes | submit req/s | submit p95 ms | placed | drain s | placements/s | queue-to-placement p50 ms | p95 ms | decision avg ms | decision p95 ms | feasible nodes (avg) | us per candidate | coord CPU % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 100 | 16.9 | 3906.38 | 100/100 | 9.6 | 10.5 | 2140.1 | 3979.7 | 11.28 | 14.175 | 100.0 | 112.8 | 81.0 |
| 1000 | 100 | 29.0 | 4669.21 | 1000/1000 | 83.0 | 12.0 | 28189.9 | 45717.0 | 9.867 | 11.682 | 100.0 | 98.7 | 85.5 |
| 5000 | 100 | 22.9 | 6481.64 | 4548/5000 | 1121.0 | 4.1 | 342696.3 | 796474.8 | 10.268 | 14.687 | 100.0 | 102.7 | 82.4 |

![scheduling-throughput](scheduling-throughput.svg)

![scheduling-latency](scheduling-latency.svg)

![scheduling-decision](scheduling-decision.svg)

## Bottlenecks

- **Placement itself is not the problem.** The per-task decision (read the snapshot, filter, score, commit) averaged
  about 10 ms and stayed there at every size (11.3, 9.9, 10.3 ms), with about 100 candidates per task. The pure
  algorithm costs 60–80 microseconds per node (see [scheduler-algorithm](scheduler-algorithm.md)), so the other
  ~9 ms of each decision is the database commit and event logging.
- **Placement is serial**, so throughput is bounded by one task per commit: 10.5 tasks/s at 100 tasks and 12.0 at
  1000, which makes 1000 tasks take 83 s and the median task wait 28 s.
- **It degrades under a deep backlog.** With 5000 tasks the rate fell to 4.1 tasks/s and the drain timeout (15 minutes)
  expired with 452 tasks still queued. The decision time did *not* grow (10.3 ms), so the extra time is spent outside the
  decision: this run overlapped 219 s of task submission, and each cycle re-reads the queue and the exclusions for up to
  500 tasks and rebuilds the node snapshot, while the load generator's submissions and 100 simulated nodes' heartbeats
  compete for the same four cores and the same database. **The cause was not profiled**; these are the candidates,
  ordered by how likely they are.
- Submission itself is slow under load (17–29 req/s, p95 up to 6.5 s), because it shares the coordinator with the
  scheduler and the heartbeats.
- One of 5000 submissions failed (success rate 99.98 %); the load generator did not record the status.

## Recommendations

1. **Profile the 5000-task run** (`py-spy` or the Pylance profiling skill) before changing anything; the numbers above
   say where the decision is cheap, not where the cycle is expensive.
2. **Batch commits**: place a cycle's decisions in one transaction (or a few) rather than one per task. This attacks the
   9 ms of overhead around a 0.1 ms decision.
3. **Skip tasks that cannot fit** within a cycle once one is found unschedulable with the same requirements
   (equivalence classes), so a queue of identical large tasks costs one evaluation.
4. Keep the single-leader design: it is the reason the scheduler is simple and correct. Scale by making the one leader
   faster, not by adding schedulers.
5. At realistic arrival rates (a handful of tasks per second) the current scheduler has large headroom; the backlog
   behaviour matters only for bursts, which is when the recommendation above applies.

## Limits of this measurement

Nodes are simulated (they heartbeat but do not run work). The queue was filled quickly by design, so queue-to-placement
times describe a burst, not steady-state submission.
