# Cluster performance

A realistic mixed load on one coordinator.

**Environment:** Windows 2025Server (AMD64), 4 logical CPUs, 4.0 GiB RAM (0.21 GiB free at start), Python 3.12.16. Load generator and coordinator share this machine. Coordinator: one `python -m nexora_coordinator` process (uvicorn, one worker) with real PostgreSQL and Redis on the same machine.

Raw data: [`cluster.json`](cluster.json). Reproduce: `python benchmarks/system_benchmarks.py cluster`.

## Metrics

Workload for 60 s: 200 nodes heartbeating every 2.0 s (100 heartbeats/s offered), 10 task submissions/s, 5 dashboard sessions polling summary, nodes and tasks every second. Tasks created: 30; queue backlog five seconds after the load stopped: 0. Coordinator average CPU 62.1 % of one core, RSS 113.7 MiB.

| traffic | requests | success | req/s | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|---:|---:|
| heartbeats | 3340 | 100.0 % | 52.6 | 1409.09 | 6002.9 | 8992.45 |
| task submissions | 30 | 100.0 % | 0.5 | 1214.43 | 5415.32 | 7334.97 |
| dashboard: summary | 44 | 100.0 % | 0.7 | 1775.09 | 7069.3 | 8738.21 |
| dashboard: nodes | 44 | 100.0 % | 0.7 | 1232.0 | 5430.0 | 7311.26 |
| dashboard: tasks | 44 | 100.0 % | 0.7 | 960.75 | 6006.03 | 7877.73 |

![cluster-latency](cluster-latency.svg)

## Bottlenecks

- **No traffic class failed** (100 % success) at 200 nodes heartbeating every 2 s (offered 100 heartbeats/s), 10 task
  submissions/s offered and five dashboards polling every second. But the coordinator **could not keep up with the
  offered rate**: heartbeats were served at 52.6 req/s against 100 offered, and only 30 tasks were created in 60 s
  against 600 offered. The load generator slows itself when responses are slow, so the figures describe a coordinator
  at saturation, which is the point of the test.
- **Everything is in one queue.** The heartbeat p95 (6.0 s) and the dashboard p95 (5.4–7.1 s) are the same order of
  magnitude as the submission p95 (5.4 s): they all wait for the same worker and the same database. Dashboards are not
  being starved by heartbeats, nor the reverse; the system is simply saturated.
- **The backlog drained**: zero queued tasks at the end, so nothing was lost or stuck, and coordinator memory stayed at
  114 MiB.
- The maximum heartbeat latency (23.7 s) is about half of the default offline threshold (45 s); at deeper saturation a
  node could be marked offline by delay alone. In production, size the coordinator so heartbeat p99 stays well below
  the offline threshold.

## Recommendations

1. Treat 100 heartbeats/s on this class of machine as beyond saturation; target half of the measured ceiling.
2. Separate the API workers from the scheduler process so a scheduling burst cannot slow heartbeats.
3. Add an overload signal: respond `503` with `Retry-After` and let the agent back off rather than queue.
4. Re-run on a dedicated machine to find the real ceiling.
