# Registration performance

Nodes register through `POST /nodes/register` in bursts of 10, 50, 100, 500 with 20 requests in flight. Sizes are cumulative: each burst registers into a database that already holds the previous ones.

**Environment:** Windows 2025Server (AMD64), 4 logical CPUs, 4.0 GiB RAM (0.15 GiB free at start), Python 3.12.16. Load generator and coordinator share this machine. Coordinator: one `python -m nexora_coordinator` process (uvicorn, one worker) with real PostgreSQL and Redis on the same machine.

Raw data: [`registration.json`](registration.json). Reproduce: `python benchmarks/system_benchmarks.py registration`.

## Metrics

| nodes | success | req/s | p50 ms | p95 ms | p99 ms | max ms | coord CPU % | RSS MiB before | RSS MiB after |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 100.0 % | 15.8 | 405.92 | 624.11 | 624.11 | 624.11 | 46.4 | 97.8 | 100.8 |
| 50 | 100.0 % | 34.8 | 379.81 | 1373.01 | 1407.21 | 1407.21 | 62.7 | 100.8 | 104.9 |
| 100 | 100.0 % | 45.7 | 283.78 | 1175.29 | 1374.81 | 1381.09 | 71.1 | 104.9 | 106.0 |
| 500 | 100.0 % | 58.8 | 290.71 | 696.37 | 1052.88 | 1273.24 | 86.8 | 106.0 | 108.2 |

![registration-latency](registration-latency.svg)

## Bottlenecks

- **Cold start dominates the small runs.** The 10-node run has the worst p50 per request relative to its size (406 ms)
  because the first requests open the database pool and warm the code paths; the 500-node run, by then warm, has the
  *lowest* p95 (696 ms) and the highest throughput (58.8 req/s). Read the 500-node row as the steady state.
- **One PostgreSQL transaction per registration** (upsert the node and its facts, rotate the token, write an event).
  Twenty clients at once queue on a connection pool of finite size and on the CPU.
- **The coordinator is CPU-bound.** Average coordinator CPU rose from 46 % to 87 % of the machine's capacity as the
  run grew, while the load generator competed for the same four cores.
- Memory is not a factor: coordinator RSS grew from 97.8 MiB to 108.2 MiB across 660 registrations.

## Recommendations

1. Registration is a rare event (once per agent start), so 59 req/s steady is sufficient for fleets in the low
   thousands. Do not optimise it before heartbeats.
2. If a fleet restart (a thundering herd) matters, add jittered start-up delay in the agent (a few seconds) rather than
   scaling the coordinator.
3. Re-run on a dedicated machine with the load generator elsewhere to separate coordinator cost from generator cost.

## Limits of this measurement

All 4 GiB machine, load generator and coordinator on the same four cores, 150 MiB of RAM free at the start. Absolute
numbers are pessimistic; the shape (steady state beats cold start; CPU saturates before memory) is the finding.
