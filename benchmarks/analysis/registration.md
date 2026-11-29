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
