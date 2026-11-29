"""System benchmarks against a real coordinator process: registration, heartbeats, scheduling, dashboard queries,
a mixed cluster workload and task execution with real agent processes.

    python benchmarks/system_benchmarks.py registration heartbeat scheduling dashboard cluster execution
    python benchmarks/system_benchmarks.py all --quick        # small sizes, for a smoke run

Results go to benchmarks/reports/*.json; `python benchmarks/report.py` turns them into the Markdown reports.
Sizes are the ones asked for (10/50/100/500 nodes, 100/1000/5000 heartbeats and tasks, 10/25/50 concurrent tasks);
`--quick` divides them down so the suite can run as a smoke test.
"""

import argparse
import asyncio
import contextlib
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from harness import (
    BenchNode,
    Coordinator,
    CpuMeter,
    Samples,
    environment,
    register_nodes,
    run_load,
    save_json,
    send_heartbeat,
    task_body,
    wait_for,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

FULL = {
    "registration": (10, 50, 100, 500),
    "heartbeat": (100, 1000, 5000),
    "scheduling": (100, 1000, 5000),
    "execution": (10, 25, 50),
}
QUICK = {
    "registration": (5, 10, 20),
    "heartbeat": (20, 100, 300),
    "scheduling": (20, 100, 200),
    "execution": (3, 5),
}


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


async def registration(sizes: tuple[int, ...]) -> dict[str, Any]:
    results = []
    async with Coordinator("registration") as coordinator:
        for size in sizes:
            rss_before = coordinator.rss_mib()
            meter = CpuMeter(coordinator.process())
            meter.start()
            samples, nodes = await register_nodes(coordinator, size, concurrency=20)
            cpu = meter.stop()
            log(
                f"registration {size}: {samples.summary()['p95_ms']} ms p95, {len(nodes)} registered"
            )
            results.append(
                {
                    "nodes": size,
                    **samples.summary(),
                    "coordinator_cpu_percent": cpu,
                    "coordinator_rss_mib_before": rss_before,
                    "coordinator_rss_mib_after": coordinator.rss_mib(),
                }
            )
        total = await coordinator.sql("SELECT count(*) AS n FROM nodes")
    return {
        "suite": "registration",
        "concurrency": 20,
        "results": results,
        "nodes_in_database": total[0]["n"],
    }


async def _heartbeat_chains(
    coordinator: Coordinator, nodes: list[BenchNode], per_node: int
) -> Samples:
    """One ordered chain of heartbeats per node (a node never sends two at once), all chains in parallel."""
    samples = Samples()

    async def chain(node: BenchNode) -> None:
        for _ in range(per_node):
            started = time.perf_counter()
            try:
                response = await send_heartbeat(coordinator, node)
            except httpx.HTTPError:
                samples.failures += 1
                continue
            elapsed = (time.perf_counter() - started) * 1000
            samples.statuses[response.status_code] = (
                samples.statuses.get(response.status_code, 0) + 1
            )
            if response.status_code == 200:
                samples.latencies_ms.append(elapsed)
            else:
                samples.failures += 1

    started = time.perf_counter()
    await asyncio.gather(*(chain(node) for node in nodes))
    samples.wall_seconds = time.perf_counter() - started
    return samples


async def heartbeat(sizes: tuple[int, ...], fleet: int = 100) -> dict[str, Any]:
    results = []
    async with Coordinator("heartbeat") as coordinator:
        _, nodes = await register_nodes(coordinator, fleet, concurrency=20)
        for total in sizes:
            per_node = max(1, total // len(nodes))
            rss_before = coordinator.rss_mib()
            meter = CpuMeter(coordinator.process())
            meter.start()
            samples = await _heartbeat_chains(coordinator, nodes, per_node)
            cpu = meter.stop()
            log(f"heartbeats {per_node * len(nodes)}: {samples.summary()['throughput_rps']} req/s")
            results.append(
                {
                    "heartbeats": per_node * len(nodes),
                    "nodes_sending": len(nodes),
                    **samples.summary(),
                    "coordinator_cpu_percent": cpu,
                    "coordinator_rss_mib_before": rss_before,
                    "coordinator_rss_mib_after": coordinator.rss_mib(),
                }
            )
        stored = await coordinator.sql("SELECT count(*) AS n FROM heartbeats")
        single = await _heartbeat_chains(coordinator, nodes[:1], 100)
    return {
        "suite": "heartbeat",
        "fleet": fleet,
        "results": results,
        "single_node_baseline": single.summary(),
        "heartbeat_rows_persisted": stored[0]["n"],
    }


class Beater:
    """Keeps a fleet of benchmark nodes alive (one heartbeat each every `period` seconds)."""

    def __init__(
        self, coordinator: Coordinator, nodes: list[BenchNode], period: float = 3.0
    ) -> None:
        self.coordinator = coordinator
        self.nodes = nodes
        self.period = period
        self.samples = Samples()
        self._task: asyncio.Task[None] | None = None

    async def _node_loop(self, node: BenchNode, offset: float) -> None:
        await asyncio.sleep(offset)
        while True:
            started = time.perf_counter()
            try:
                response = await send_heartbeat(self.coordinator, node)
                if response.status_code == 200:
                    self.samples.latencies_ms.append((time.perf_counter() - started) * 1000)
                else:
                    self.samples.failures += 1
            except httpx.HTTPError:
                self.samples.failures += 1
            await asyncio.sleep(self.period)

    def start(self) -> None:
        self._tasks = [
            asyncio.create_task(self._node_loop(node, self.period * i / len(self.nodes)))
            for i, node in enumerate(self.nodes)
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def _scheduling_cluster(coordinator: Coordinator, fleet: int) -> list[BenchNode]:
    _, nodes = await register_nodes(coordinator, fleet, concurrency=20, cores=256, ram_mib=262144)
    await run_load([lambda n=n: send_heartbeat(coordinator, n) for n in nodes], 50)  # type: ignore[misc]
    return nodes


async def scheduling(
    sizes: tuple[int, ...], fleet: int = 100, keep_open: bool = False
) -> dict[str, Any]:
    results = []
    async with Coordinator(
        "scheduling",
        scheduler_batch_size=500,
        scheduler_interval_seconds=0.5,
        tasks_assignment_timeout_seconds=86400,
    ) as coordinator:
        nodes = await _scheduling_cluster(coordinator, fleet)
        beater = Beater(coordinator, nodes)
        beater.start()
        client = coordinator.client
        assert client is not None
        index = 0
        for total in sizes:
            prefix = f"s{total}-"
            meter = CpuMeter(coordinator.process())
            meter.start()
            submitted = time.perf_counter()

            def submit(i: int, prefix: str = prefix) -> Any:
                async def call() -> httpx.Response:
                    body = task_body(i)
                    body["name"] = f"{prefix}{i:06d}"
                    return await client.post("/tasks", json=body, headers=coordinator.operator)

                return call

            samples = await run_load([submit(i) for i in range(total)], 50)
            index += total

            async def drained(prefix: str = prefix, total: int = total) -> bool:
                rows = await coordinator.sql(
                    f"SELECT count(*) AS n FROM tasks WHERE name LIKE '{prefix}%' AND status IN ('created','queued')"
                )
                return bool(rows[0]["n"] == 0)

            finished = await wait_for(drained, timeout=900, interval=1.0)
            drain_seconds = time.perf_counter() - submitted
            cpu = meter.stop()
            placed = await coordinator.sql(
                f"""SELECT count(*) AS n,
                           percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM (h.decided_at - t.created_at))*1000) AS p50,
                           percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM (h.decided_at - t.created_at))*1000) AS p95,
                           max(extract(epoch FROM (h.decided_at - t.created_at))*1000) AS mx
                    FROM tasks t JOIN placement_history h ON h.task_id = t.id AND h.outcome = 'placed'
                    WHERE t.name LIKE '{prefix}%'"""
            )
            metrics = (await client.get("/scheduler/metrics", headers=coordinator.operator)).json()
            duration = metrics["placement_duration"]
            candidates = metrics["candidate_count"]
            row = placed[0]
            log(
                f"scheduling {total}: placed {row['n']} in {drain_seconds:.1f}s (drained={finished})"
            )
            results.append(
                {
                    "tasks": total,
                    "nodes": fleet,
                    "submit": samples.summary(),
                    "all_placed": finished,
                    "placed": int(row["n"]),
                    "queue_to_placement_p50_ms": round(float(row["p50"] or 0), 1),
                    "queue_to_placement_p95_ms": round(float(row["p95"] or 0), 1),
                    "queue_to_placement_max_ms": round(float(row["mx"] or 0), 1),
                    "drain_seconds": round(drain_seconds, 1),
                    "placements_per_second": round(int(row["n"]) / drain_seconds, 1)
                    if drain_seconds
                    else 0,
                    "decision_p50_ms": round(duration["p50_seconds"] * 1000, 3),
                    "decision_p95_ms": round(duration["p95_seconds"] * 1000, 3),
                    "decision_avg_ms": round(duration["avg_seconds"] * 1000, 3),
                    "avg_feasible_candidates": candidates["avg"],
                    "per_candidate_us": round(
                        duration["avg_seconds"] * 1e6 / max(candidates["avg"], 1), 1
                    ),
                    "coordinator_cpu_percent": cpu,
                    "coordinator_rss_mib": coordinator.rss_mib(),
                }
            )
        await beater.stop()
        extra: dict[str, Any] = {}
        if keep_open:
            extra = await _dashboard_queries(coordinator)
    return {
        "suite": "scheduling",
        "scheduler_batch_size": 500,
        "scheduler_interval_seconds": 0.5,
        "results": results,
        **extra,
    }


async def _dashboard_queries(coordinator: Coordinator) -> dict[str, Any]:
    """Time the reads the dashboard polls, on the data the scheduling run left behind."""
    client = coordinator.client
    assert client is not None
    task_id = (
        await client.get("/tasks", params={"limit": 1}, headers=coordinator.operator)
    ).json()["items"][0]["id"]
    node_id = (
        await client.get("/nodes", params={"limit": 1}, headers=coordinator.operator)
    ).json()["items"][0]["id"]
    endpoints = {
        "GET /cluster/summary": ("/cluster/summary", {}),
        "GET /nodes?limit=200": ("/nodes", {"limit": 200}),
        "GET /nodes/{id}?history_minutes=60": (f"/nodes/{node_id}", {"history_minutes": 60}),
        "GET /tasks?limit=50": ("/tasks", {"limit": 50}),
        "GET /tasks?status=queued": ("/tasks", {"status": "queued", "limit": 50}),
        "GET /tasks/{id}": (f"/tasks/{task_id}", {}),
        "GET /tasks/{id}/logs": (f"/tasks/{task_id}/logs", {}),
        "GET /scheduler/history?limit=50": ("/scheduler/history", {"limit": 50}),
        "GET /scheduler/status": ("/scheduler/status", {}),
        "GET /scheduler/metrics": ("/scheduler/metrics", {}),
        "GET /health": ("/health", {}),
    }
    counts = await coordinator.sql(
        "SELECT (SELECT count(*) FROM tasks) AS tasks, (SELECT count(*) FROM nodes) AS nodes"
    )
    out = []
    for label, (path, params) in endpoints.items():
        for concurrency in (1, 10):
            ops = [
                lambda p=path, q=params: client.get(p, params=q, headers=coordinator.operator)  # type: ignore[misc]
                for _ in range(100)
            ]
            samples = await run_load(ops, concurrency)
            out.append({"endpoint": label, "concurrency": concurrency, **samples.summary()})
        log(f"dashboard query {label}: p95 {out[-2]['p95_ms']} ms (1 client)")
    return {
        "dashboard": {
            "dataset": {"tasks": counts[0]["tasks"], "nodes": counts[0]["nodes"]},
            "results": out,
        }
    }


async def dashboard(sizes: tuple[int, ...]) -> dict[str, Any]:
    result = await scheduling((sizes[-1],), fleet=100, keep_open=True)
    return {"suite": "dashboard", **result["dashboard"], "scheduling_run": result["results"][0]}


async def cluster(
    duration: int, fleet: int = 200, rate: float = 10.0, pollers: int = 5
) -> dict[str, Any]:
    """A mixed workload: a fleet heartbeating, a steady stream of submissions and dashboards polling."""
    async with Coordinator(
        "cluster",
        scheduler_batch_size=200,
        scheduler_interval_seconds=0.5,
        tasks_assignment_timeout_seconds=86400,
    ) as coordinator:
        nodes = await _scheduling_cluster(coordinator, fleet)
        beater = Beater(coordinator, nodes, period=2.0)
        beater.start()
        client = coordinator.client
        assert client is not None
        submit_samples, poll_samples = (
            Samples(),
            {"summary": Samples(), "nodes": Samples(), "tasks": Samples()},
        )
        stop = asyncio.Event()

        async def submitter() -> None:
            index = 0
            started = time.perf_counter()
            while not stop.is_set():
                t0 = time.perf_counter()
                try:
                    response = await client.post(
                        "/tasks", json=task_body(index), headers=coordinator.operator
                    )
                    if response.status_code == 201:
                        submit_samples.latencies_ms.append((time.perf_counter() - t0) * 1000)
                    else:
                        submit_samples.failures += 1
                except httpx.HTTPError:
                    submit_samples.failures += 1
                index += 1
                delay = started + index / rate - time.perf_counter()
                if delay > 0:
                    await asyncio.sleep(delay)

        async def poller() -> None:
            while not stop.is_set():
                for name, path, params in (
                    ("summary", "/cluster/summary", {}),
                    ("nodes", "/nodes", {"limit": 200}),
                    ("tasks", "/tasks", {"limit": 50}),
                ):
                    t0 = time.perf_counter()
                    try:
                        response = await client.get(
                            path, params=params, headers=coordinator.operator
                        )
                        if response.status_code == 200:
                            poll_samples[name].latencies_ms.append(
                                (time.perf_counter() - t0) * 1000
                            )
                        else:
                            poll_samples[name].failures += 1
                    except httpx.HTTPError:
                        poll_samples[name].failures += 1
                await asyncio.sleep(1.0)

        meter = CpuMeter(coordinator.process())
        meter.start()
        started = time.perf_counter()
        workers = [asyncio.create_task(submitter())] + [
            asyncio.create_task(poller()) for _ in range(pollers)
        ]
        await asyncio.sleep(duration)
        stop.set()
        await asyncio.gather(*workers)
        wall = time.perf_counter() - started
        cpu = meter.stop()
        for samples in (submit_samples, *poll_samples.values()):
            samples.wall_seconds = wall
        beater.samples.wall_seconds = wall
        await asyncio.sleep(5)
        await beater.stop()
        counts = await coordinator.sql(
            "SELECT count(*) FILTER (WHERE status IN ('created','queued')) AS backlog, count(*) AS total FROM tasks"
        )
        rss = coordinator.rss_mib()
    log(f"cluster: {counts[0]['total']} tasks, backlog {counts[0]['backlog']}")
    return {
        "suite": "cluster",
        "duration_seconds": duration,
        "fleet": fleet,
        "heartbeat_period_seconds": 2.0,
        "submit_rate_per_second": rate,
        "dashboard_pollers": pollers,
        "heartbeats": beater.samples.summary(),
        "submissions": submit_samples.summary(),
        "polling": {name: samples.summary() for name, samples in poll_samples.items()},
        "tasks_total": counts[0]["total"],
        "queue_backlog_at_end": counts[0]["backlog"],
        "coordinator_cpu_percent": cpu,
        "coordinator_rss_mib": rss,
    }


async def execution(sizes: tuple[int, ...], agents: int = 2, seconds: int = 4) -> dict[str, Any]:
    from agent_process import (
        AgentProcess,  # tests/ is on sys.path; the same harness the e2e suite uses
    )

    results = []
    async with Coordinator(
        "execution",
        scheduler_interval_seconds=0.3,
        agent_heartbeat_interval_seconds=1,
        liveness_persist_interval_seconds=1,
        failover_heartbeat_timeout_seconds=60,
        failover_running_grace_seconds=300,
    ) as coordinator:
        client = coordinator.client
        assert client is not None
        tmp = Path(os.environ.get("TEMP", ".")) / f"nexora-bench-{coordinator.database}"
        tmp.mkdir(parents=True, exist_ok=True)
        procs = []
        for i in range(agents):
            work = tmp / f"agent-{i}"
            work.mkdir(parents=True, exist_ok=True)
            agent = AgentProcess(
                coordinator.url,
                work,
                name=f"bench-agent-{i}",
                separate_machine=True,
                NEXORA_AGENT_JOIN_TOKEN="dmj_" + "bench" * 8,
            )
            agent.start()
            procs.append(agent)
        try:

            async def online() -> bool:
                nodes = (await client.get("/nodes", headers=coordinator.operator)).json()["items"]
                return sum(n["status"] != "offline" for n in nodes) >= agents

            if not await wait_for(online, 90):
                raise RuntimeError("the benchmark agents did not register")
            for total in sizes:
                prefix = f"x{total}-"
                program = f"import time; print('start', flush=True); time.sleep({seconds}); print('end', flush=True)"

                def submit(i: int, prefix: str = prefix, program: str = program) -> Any:
                    async def call() -> httpx.Response:
                        body = task_body(i)
                        body["name"] = f"{prefix}{i:04d}"
                        body["command"] = ["python", "-c", program]
                        return await client.post("/tasks", json=body, headers=coordinator.operator)

                    return call

                begun = time.perf_counter()
                samples = await run_load([submit(i) for i in range(total)], 25)
                peak = 0

                async def done(prefix: str = prefix, total: int = total) -> bool:
                    nonlocal peak
                    summary = (
                        await client.get("/cluster/summary", headers=coordinator.operator)
                    ).json()
                    peak = max(peak, summary["tasks"]["running"])
                    rows = await coordinator.sql(
                        f"SELECT count(*) AS n FROM tasks WHERE name LIKE '{prefix}%' AND status IN ('success','failed')"
                    )
                    return bool(rows[0]["n"] >= total)

                finished = await wait_for(done, timeout=300, interval=0.5)
                makespan = time.perf_counter() - begun
                stats = await coordinator.sql(
                    f"""SELECT count(*) FILTER (WHERE t.status = 'success') AS ok,
                               count(*) FILTER (WHERE t.status = 'failed') AS bad,
                               percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM (t.started_at - h.decided_at))*1000) AS s50,
                               percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM (t.started_at - h.decided_at))*1000) AS s95,
                               percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM (h.decided_at - t.created_at))*1000) AS q50,
                               percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM (t.completed_at - t.started_at))) AS r50
                        FROM tasks t JOIN placement_history h ON h.task_id = t.id AND h.outcome = 'placed'
                        WHERE t.name LIKE '{prefix}%'"""
                )
                row = stats[0]
                ok, bad = int(row["ok"]), int(row["bad"])
                log(
                    f"execution {total}: {ok} ok / {bad} failed, peak running {peak}, makespan {makespan:.1f}s"
                )
                results.append(
                    {
                        "concurrent_tasks": total,
                        "agents": agents,
                        "task_seconds": seconds,
                        "submit": samples.summary(),
                        "completed": finished,
                        "succeeded": ok,
                        "failed": bad,
                        "success_rate": round(ok / total, 4),
                        "peak_running": peak,
                        "makespan_seconds": round(makespan, 1),
                        "queue_to_placement_p50_ms": round(float(row["q50"] or 0), 1),
                        "placement_to_start_p50_ms": round(float(row["s50"] or 0), 1),
                        "placement_to_start_p95_ms": round(float(row["s95"] or 0), 1),
                        "run_duration_p50_seconds": round(float(row["r50"] or 0), 2),
                        "coordinator_rss_mib": coordinator.rss_mib(),
                    }
                )
        finally:
            for agent in procs:
                agent.kill()
    return {
        "suite": "execution",
        "engine": "local",
        "note": "tasks ran as local processes: this machine has no Docker. 'placement_to_start' is the "
        "assignment-delivery plus process-start latency, the local analogue of container startup.",
        "results": results,
    }


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "suites",
        nargs="+",
        choices=[
            "registration",
            "heartbeat",
            "scheduling",
            "dashboard",
            "cluster",
            "execution",
            "all",
        ],
    )
    parser.add_argument("--quick", action="store_true", help="small sizes for a smoke run")
    parser.add_argument("--cluster-seconds", type=int, default=60)
    args = parser.parse_args()
    sizes = QUICK if args.quick else FULL
    chosen = (
        ["registration", "heartbeat", "scheduling", "cluster", "execution"]
        if "all" in args.suites
        else args.suites
    )
    env = environment()
    for suite in chosen:
        log(f"=== {suite}")
        if suite == "registration":
            data = await registration(sizes["registration"])
        elif suite == "heartbeat":
            data = await heartbeat(sizes["heartbeat"])
        elif suite == "scheduling":
            data = await scheduling(sizes["scheduling"], keep_open="dashboard" not in args.suites)
            if "dashboard" in data:  # the dashboard report comes from the data this run left behind
                save_json(
                    "dashboard-quick" if args.quick else "dashboard",
                    {
                        "suite": "dashboard",
                        **data.pop("dashboard"),
                        "environment": env,
                        "quick": args.quick,
                    },
                )
        elif suite == "dashboard":
            data = await dashboard(sizes["scheduling"])
        elif suite == "cluster":
            data = await cluster(10 if args.quick else args.cluster_seconds)
        else:
            data = await execution(sizes["execution"])
        data["environment"] = env
        data["quick"] = args.quick
        save_json(suite if not args.quick else f"{suite}-quick", data)


if __name__ == "__main__":
    asyncio.run(main())
