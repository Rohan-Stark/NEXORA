# Heartbeat performance

A fleet of 100 registered nodes sends ordered heartbeats (one chain per node, all chains in parallel) through `POST /nodes/heartbeat`: totals of 100, 1000, 5000.

**Environment:** Windows 2025Server (AMD64), 4 logical CPUs, 4.0 GiB RAM (0.15 GiB free at start), Python 3.12.16. Load generator and coordinator share this machine. Coordinator: one `python -m nexora_coordinator` process (uvicorn, one worker) with real PostgreSQL and Redis on the same machine.

Raw data: [`heartbeat.json`](heartbeat.json). Reproduce: `python benchmarks/system_benchmarks.py heartbeat`.

## Metrics

| heartbeats | nodes | success | req/s | p50 ms | p95 ms | p99 ms | coord CPU % | RSS MiB after |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 100 | 100.0 % | 65.4 | 839.41 | 1384.83 | 1467.47 | 81.4 | 105.7 |
| 1000 | 100 | 100.0 % | 78.7 | 718.28 | 3303.03 | 4761.54 | 76.3 | 105.6 |
| 5000 | 100 | 100.0 % | 70.2 | 922.9 | 3997.68 | 6202.96 | 69.4 | 109.7 |

Uncontended baseline (one node, 100 sequential heartbeats): p50 20.82 ms, p95 28.59 ms, 46.1 req/s. Rows persisted to PostgreSQL by the whole run: 300 (heartbeats are sampled to the database, not stored one for one).

![heartbeat-throughput](heartbeat-throughput.svg)

![heartbeat-latency](heartbeat-latency.svg)

## Bottlenecks

- **Throughput is flat at about 65–79 requests per second regardless of volume** (100, 1000 and 5000 heartbeats: 65.4,
  78.7 and 70.2 req/s). A flat ceiling means a saturated resource, not a growth problem: the coordinator never degraded
  as the volume grew fifty-fold, and memory stayed at about 105–110 MiB.
- **Latency is queueing, not work.** A single node sending alone sees a 21 ms mean (28.6 ms p95); with 100 nodes
  sending at once the mean is 0.8–1.3 s. The same requests, the same code; the difference is the line at the door.
- **Why the ceiling.** A heartbeat is one PostgreSQL transaction that takes a row lock on the node (`SELECT ... FOR
  UPDATE`), reconciles the node's reported tasks, writes the newest sample to Redis and, at most once per interval,
  persists a sample. Coordinator CPU sat at 69–81 %, so the work is Python and SQL round trips on a machine whose CPU
  the load generator also uses. Only 300 heartbeat rows were persisted for 6 100 heartbeats, which confirms that the
  persistence throttle works: the write amplification is the row lock and reconcile, not the history table.
- The failure rate is zero at every volume, including a p99 of 6.2 s at 5000: the system slows down, it does not drop.

## What this means for fleet size

At the default 5-second interval a node costs 0.2 req/s, so 70 req/s on this machine is roughly **350 nodes**; the
documented target is a few hundred. A dedicated server with the load generator elsewhere should do considerably better,
but that is an estimate, not a measurement.

## Recommendations

1. **Make the Redis write the fast path** and move reconciliation to a cheaper check: compare the reported task list with
   a hash kept in Redis and take the row lock only when it differs (the common case is that nothing changed).
2. **Run several coordinator workers** for the API (the scheduler remains single-leader). Throughput should scale with
   cores because the work is CPU- and round-trip-bound.
3. Lengthen the heartbeat interval for idle nodes (an adaptive interval returned in the heartbeat response).
4. Re-measure with the load generator on another machine before drawing a capacity number.
