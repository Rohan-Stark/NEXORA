# benchmarks

Reproducible performance measurements: scheduler throughput and latency, heartbeat ingestion, log
ingestion, dashboard query cost.

- **Owner:** Platform Engineer.
- Every benchmark records hardware, versions, dataset size and command to reproduce, and uses real
  components and real generated load against real PostgreSQL and Redis. Results are stored with the
  benchmark, not in chat.
- Benchmarks inform design records (for example scheduler algorithm selection) and are not gates until a
  baseline exists.
- **Status:** empty until there is code to measure.
