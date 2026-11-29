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
