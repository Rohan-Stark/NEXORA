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
