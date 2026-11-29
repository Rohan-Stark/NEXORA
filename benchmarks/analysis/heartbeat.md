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
