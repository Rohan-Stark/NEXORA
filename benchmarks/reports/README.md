# Benchmark reports

Measured on one development machine: Windows, 4 logical cores, 4 GiB RAM (about 150–200 MiB free at the start of each
run), PostgreSQL and Redis local, **the load generator and the coordinator on the same cores**, no Docker. The numbers
are therefore pessimistic and are comparable only with each other; see each report's "limits" section.

| Report | Question | Headline |
|--------|----------|----------|
| [registration](registration.md) | How fast can nodes join? | 10/50/100/500 nodes, 100 % success; 59 req/s steady state, p95 under 1.4 s |
| [heartbeat](heartbeat.md) | How many heartbeats can one coordinator absorb? | 100/1000/5000 heartbeats, 0 failures; flat 65–79 req/s ceiling (about 350 nodes at 5 s) |
| [scheduler](scheduling.md) | How fast are tasks placed end to end? | 100/1000/5000 tasks: 10.5, 12.0, 4.1 placements/s; decision about 10 ms; deep backlog degrades |
| [scheduler algorithm](scheduler-algorithm.md) | What does the placement engine cost alone? | 60–80 microseconds per node |
| [execution](execution.md) | What happens with 10/25/50 concurrent tasks? | 100 % success; start latency grows 0.6 s, 2.3 s, 10 s (local engine) |
| [dashboard](dashboard.md) | Can the console reads keep up? | p95 under 300 ms for one client; summary 1 s at ten clients |
| [cluster](cluster.md) | A mixed realistic load | 200 nodes, submissions and pollers: no failures, but saturated |

## Reproduce

```bash
export NEXORA_TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/postgres
export NEXORA_TEST_REDIS_URL=redis://127.0.0.1:6379/15
python benchmarks/system_benchmarks.py registration heartbeat scheduling cluster execution
python benchmarks/scheduler_benchmark.py --json benchmarks/reports/scheduler-algorithm.json
python benchmarks/report.py
```

The `*.json` files are the raw measurements; the `.md` files embed them with charts (`*.svg`) and the hand-written
analysis in `benchmarks/analysis/`. Add `--quick` to any run for a fast smoke version.

## What these benchmarks do not show

- Container start-up: the execution suite used the local process engine because this machine has no Docker.
- Real GPU or multi-machine networks: nodes in the registration, heartbeat and scheduling suites are simulated
  (they speak the real protocol but run no work).
- A dedicated server. Treat the ceilings as lower bounds.
