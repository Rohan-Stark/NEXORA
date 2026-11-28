# Scheduler benchmarks

`benchmarks/scheduler_benchmark.py` times `DefaultPlacementEngine.decide` (all filters, scoring, selection and
the explanation) for a deterministic mixed fleet of 10, 50, 100 and 500 nodes (about 60 % Linux, 20 %
Windows, 20 % macOS, one in six with a GPU, varied load). It is pure in-process work: no PostgreSQL, Redis or
network, so it measures the algorithm and not the deployment.

```console
python benchmarks/scheduler_benchmark.py --iterations 300 --json bench.json
```

## Result

Measured on this development machine (Windows, AMD64, Python 3.12.16), 300 iterations per size after
warm-up, with other processes running:

| nodes | feasible | mean ms | p50 ms | p95 ms | max ms | us/node |
|------:|---------:|--------:|-------:|-------:|-------:|--------:|
| 10 | 9 | 0.649 | 0.588 | 0.975 | 1.255 | 64.91 |
| 50 | 43 | 4.74 | 3.538 | 5.478 | 77.78 | 94.8 |
| 100 | 89 | 9.166 | 6.785 | 11.723 | 79.244 | 91.66 |
| 500 | 449 | 39.941 | 32.065 | 98.621 | 129.89 | 79.88 |

Reading the numbers:

- Cost is linear in node count, roughly 65 to 95 microseconds per node (about 80 microseconds at 500).
- The `max` and the 500-node p95 include scheduling noise from the operating system and garbage collection on
  a busy workstation; treat them as an upper bound, not a guarantee.
- A decision at 500 nodes takes tens of milliseconds, well below the default 2 s scheduler interval. The
  end-to-end cycle is dominated by the database reads in `SchedulerService._snapshots`, which are not part
  of this benchmark.

## Guard in the test suite

`tests/unit/test_scheduler_benchmark.py` checks that the harness runs for all four sizes and that a 500-node
decision stays under one second (a regression guard, not a performance claim). The benchmark does not run
in CI as a gate because timing on shared runners is noisy.
