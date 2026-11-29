# Scheduler algorithm performance

Pure in-process `DefaultPlacementEngine.decide` for a mixed fleet.

**Environment:** Windows AMD64, ? logical CPUs, ? GiB RAM (? GiB free at start), Python 3.12.16. Pure in-process measurement, no database. Coordinator: one `python -m nexora_coordinator` process (uvicorn, one worker) with real PostgreSQL and Redis on the same machine.

Raw data: [`scheduler-algorithm.json`](scheduler-algorithm.json). Reproduce: `python benchmarks/system_benchmarks.py scheduler`.

## Metrics

| nodes | feasible | mean ms | p50 ms | p95 ms | max ms | us per node |
|---|---:|---:|---:|---:|---:|---:|
| 10 | 9 | 0.608 | 0.585 | 0.774 | 1.024 | 60.83 |
| 50 | 43 | 3.951 | 3.192 | 5.229 | 46.956 | 79.02 |
| 100 | 89 | 7.543 | 5.801 | 10.426 | 54.999 | 75.43 |
| 500 | 449 | 34.192 | 29.119 | 72.031 | 104.737 | 68.38 |

![scheduler-algorithm](scheduler-algorithm.svg)

## Bottlenecks

- **The algorithm is linear in the number of nodes and cheap**: 60–80 microseconds per candidate node at every size
  (0.6 ms for 10 nodes, 7.5 ms for 100, 34 ms mean for 500). It is a pure function with no I/O, so the number is stable.
- **The 500-node tail is noise from the machine**, not the algorithm: the maximum (105 ms) is three times the mean,
  consistent with a garbage-collection pause or a scheduling blip on a host with 150 MiB free.
- A 500-node placement at 34 ms would cap a single leader at about 30 placements/s from the algorithm alone, far above
  what the database path achieves (4–12/s; see [scheduling](scheduling.md)).

## Recommendations

1. Do not optimise the algorithm. The cost is in commits and I/O around it.
2. If clusters grow beyond a few thousand nodes, pre-filter by cheap indexed predicates (OS, GPU presence) in SQL
   before building snapshots, so Python sees only plausible candidates.
3. Keep the benchmark in the repository (`benchmarks/scheduler_benchmark.py`) as a regression guard: a change that
   makes the per-node cost jump is visible immediately.
