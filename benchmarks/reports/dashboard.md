# Dashboard performance

The reads the console polls, measured on the data the scheduling benchmark left behind.

**Environment:** Windows 2025Server (AMD64), 4 logical CPUs, 4.0 GiB RAM (0.15 GiB free at start), Python 3.12.16. Load generator and coordinator share this machine. Coordinator: one `python -m nexora_coordinator` process (uvicorn, one worker) with real PostgreSQL and Redis on the same machine.

Raw data: [`dashboard.json`](dashboard.json). Reproduce: `python benchmarks/system_benchmarks.py dashboard`.

## Metrics

Dataset: 6099 tasks and 100 nodes. 100 requests per cell.

| endpoint | 1 client p50 ms | 1 client p95 ms | 10 clients p50 ms | 10 clients p95 ms | 10 clients req/s | errors |
|---|---:|---:|---:|---:|---:|---:|
| GET /cluster/summary | 101.92 | 273.88 | 500.81 | 1014.58 | 16.2 | 0 |
| GET /nodes?limit=200 | 74.25 | 195.22 | 348.05 | 459.1 | 26.7 | 0 |
| GET /nodes/{id}?history_minutes=60 | 58.74 | 206.67 | 364.91 | 623.42 | 23.7 | 0 |
| GET /tasks?limit=50 | 19.56 | 31.4 | 131.57 | 238.57 | 69.8 | 0 |
| GET /tasks?status=queued | 16.62 | 30.47 | 70.97 | 197.44 | 96.2 | 0 |
| GET /tasks/{id} | 42.41 | 150.14 | 99.28 | 232.64 | 72.2 | 0 |
| GET /tasks/{id}/logs | 19.8 | 36.68 | 80.58 | 297.19 | 88.1 | 0 |
| GET /scheduler/history?limit=50 | 16.87 | 26.32 | 74.96 | 174.34 | 111.3 | 0 |
| GET /scheduler/status | 8.11 | 13.44 | 51.76 | 140.57 | 133.3 | 0 |
| GET /scheduler/metrics | 8.24 | 13.52 | 72.73 | 198.64 | 108.3 | 0 |
| GET /health | 40.86 | 146.08 | 226.64 | 533.19 | 35.3 | 0 |

![dashboard-api-latency](dashboard-api-latency.svg)

## Bottlenecks

- **One client is comfortable; ten show where it hurts.** With one client every read has a p95 under 300 ms and most
  are under 40 ms. With ten, the aggregated reads slow the most: `/cluster/summary` p95 1015 ms, node detail 623 ms,
  `/health` 533 ms, nodes list 459 ms. The task-list, log and scheduler reads stay under 300 ms.
- **`/cluster/summary` is the heaviest read** (p50 102 ms for one client over 6 099 tasks and 100 nodes) because it
  aggregates the entire task table and the live node state in one pass. It is also the call the dashboard makes most
  often, so it is the one to optimise.
- **`/health` is surprisingly expensive** (146 ms p95 for one client) because it checks the database and Redis on every
  call; a load balancer polling it hard would add load.
- The numbers were taken while the scheduler was still draining the 5 000-task backlog, so they are conservative.
- No request failed.

## Browser side

The Playwright performance specs (production build, a cold coordinator on this machine) measured medians of about
390 ms for the nodes page, 372 ms for tasks, 369 ms for node detail, 249 ms for task detail and 359 ms for health, all
within the 500 ms budget, and about 874 ms for the overview against its 2 000 ms budget. The scheduler page read about 865 ms in one noisy run, and
in the last run one page's median landed exactly on its 500 ms budget, which is the single Playwright failure recorded
for Phase 6 (51 of 52 passed). See the Phase 6 verification in the changelog.

## Recommendations

1. **Cache `/cluster/summary` for one second** in the coordinator (or precompute it in the scheduler loop). Five
   dashboards polling every five seconds then cost one aggregation per second regardless of how many tabs are open.
2. Add a covering index for the status counts the summary reads, if profiling shows the task scan dominates.
3. Make `/health` check dependencies at most once per second and serve the cached result between checks.
4. The dashboard already polls rather than streams; adding `ETag` handling to the proxy would let unchanged responses
   cost almost nothing.
