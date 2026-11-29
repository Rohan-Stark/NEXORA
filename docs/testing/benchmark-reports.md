# Benchmark reports

The full reports (metrics tables, SVG charts, bottleneck analysis and recommendations) are generated into
`benchmarks/reports/` in the repository: `registration.md`, `heartbeat.md`, `scheduling.md`, `scheduler-algorithm.md`,
`execution.md`, `dashboard.md` and `cluster.md`, each next to the raw JSON it was built from. This page summarises them;
the algorithm-level guard in the test suite is described in [scheduler benchmarks](benchmarks.md).

## Conditions

One development machine: Windows, 4 logical cores, **4 GiB RAM with only 150-200 MiB free**, local PostgreSQL and Redis, the
load generator and the coordinator on the same cores, **no Docker** (execution used the local process engine), simulated
nodes for the registration, heartbeat and scheduling suites. Every number is pessimistic and comparable only with the others.

## Results

| Suite | Load | Result |
|-------|------|--------|
| Registration | 10, 50, 100, 500 nodes (20 concurrent) | 100 % success; 59 req/s steady state at 500; p95 0.7-1.4 s; coordinator CPU 46 % to 87 %; memory +10 MiB |
| Heartbeats | 100, 1 000, 5 000 from 100 nodes | 0 failures; 65.4, 78.7, 70.2 req/s (flat ceiling); p95 1.4, 3.3, 4.0 s; single-node baseline 21 ms mean |
| Scheduling (end to end) | 100, 1 000, 5 000 tasks onto 100 nodes | 10.5, 12.0, 4.1 placements/s; decision about 10 ms; the 5 000 run left 452 tasks queued after 15 minutes |
| Scheduler algorithm | 10, 50, 100, 500 nodes in process | 0.6, 4.0, 7.5, 34 ms mean; 60-80 microseconds per node |
| Execution | 10, 25, 50 concurrent tasks, 2 agents | 100 % success; placement-to-start p50 0.6, 2.3, 10.0 s |
| Dashboard reads | 11 endpoints, 1 and 10 clients, 6 099 tasks | p95 under 300 ms for one client; `/cluster/summary` 1.0 s at ten clients |
| Mixed cluster | 200 nodes, 10 tasks/s offered, 5 pollers, 60 s | 0 failures; heartbeats 52.6 req/s served of 100 offered; backlog drained to zero |

## What the numbers say

1. **Heartbeats are the first scaling limit**: a flat 65-79 req/s means a saturated resource, about 350 nodes at the default
   5-second interval. One transaction with a row lock per heartbeat is the design cost.
2. **The scheduler algorithm is cheap; the commit around it is not.** Placement is serial at about 10 ms per task and slows
   behind a deep backlog (cause not yet profiled).
3. **Nothing failed under overload; everything slowed.** Latency grew into seconds while success stayed at 100 % in every suite.
4. **The aggregated dashboard read is the heaviest query** and the best candidate for a short cache.

## Reproduce

```bash
python benchmarks/system_benchmarks.py registration heartbeat scheduling cluster execution
python benchmarks/scheduler_benchmark.py --json benchmarks/reports/scheduler-algorithm.json
python benchmarks/report.py
```

Set `NEXORA_TEST_DATABASE_URL` and `NEXORA_TEST_REDIS_URL` first; add `--quick` for a smoke version.
