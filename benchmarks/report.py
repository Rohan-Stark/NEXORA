"""Turn benchmarks/reports/*.json into Markdown reports with SVG charts.

    python benchmarks/report.py

Each report has: metrics, a chart, bottlenecks and recommendations. The numbers come from the JSON the benchmarks
wrote; the written analysis lives in benchmarks/analysis/<suite>.md (hand-written after reading the numbers, kept
under version control, and checked to exist so a report never ships without it).
"""

import json
from pathlib import Path
from typing import Any

from charts import bar_chart

HERE = Path(__file__).resolve().parent
REPORTS = HERE / "reports"
ANALYSIS = HERE / "analysis"


def load(name: str) -> dict[str, Any] | None:
    path = REPORTS / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---:" if i else "---" for i in range(len(headers))) + "|",
    ]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def environment_block(data: dict[str, Any]) -> str:
    env = data["environment"]
    return (
        f"**Environment:** {env['os']}, {env['cpu_logical']} logical CPUs, {env['ram_total_gib']} GiB RAM "
        f"({env['ram_available_gib_at_start']} GiB free at start), Python {env['python']}. "
        f"{env['note'].capitalize()}. Coordinator: one `python -m nexora_coordinator` process (uvicorn, one worker) "
        "with real PostgreSQL and Redis on the same machine."
    )


def write(
    name: str, title: str, intro: str, body: str, charts: dict[str, str], data: dict[str, Any]
) -> None:
    analysis = ANALYSIS / f"{name}.md"
    if not analysis.exists():
        raise SystemExit(
            f"missing {analysis}: write the bottleneck and recommendation analysis first"
        )
    for chart_name, svg in charts.items():
        (REPORTS / f"{chart_name}.svg").write_text(svg, encoding="utf-8")
    images = "\n\n".join(f"![{chart_name}]({chart_name}.svg)" for chart_name in charts)
    text = (
        f"# {title}\n\n{intro}\n\n{environment_block(data)}\n\n"
        f"Raw data: [`{name}.json`]({name}.json). Reproduce: `python benchmarks/system_benchmarks.py {data['suite']}`.\n\n"
        f"## Metrics\n\n{body}\n\n{images}\n\n{analysis.read_text(encoding='utf-8').strip()}\n"
    )
    (REPORTS / f"{name}.md").write_text(text, encoding="utf-8")
    print("wrote", REPORTS / f"{name}.md")


def registration() -> None:
    data = load("registration")
    if not data:
        return
    rows = data["results"]
    body = table(
        [
            "nodes",
            "success",
            "req/s",
            "p50 ms",
            "p95 ms",
            "p99 ms",
            "max ms",
            "coord CPU %",
            "RSS MiB before",
            "RSS MiB after",
        ],
        [
            [
                r["nodes"],
                f"{r['success_rate'] * 100:.1f} %",
                r["throughput_rps"],
                r["p50_ms"],
                r["p95_ms"],
                r["p99_ms"],
                r["max_ms"],
                r["coordinator_cpu_percent"],
                r["coordinator_rss_mib_before"],
                r["coordinator_rss_mib_after"],
            ]
            for r in rows
        ],
    )
    labels = [str(r["nodes"]) for r in rows]
    charts = {
        "registration-latency": bar_chart(
            "Registration latency by burst size (concurrency 20)",
            labels,
            {
                "p50": [r["p50_ms"] for r in rows],
                "p95": [r["p95_ms"] for r in rows],
                "p99": [r["p99_ms"] for r in rows],
            },
            "milliseconds",
        )
    }
    write(
        "registration",
        "Registration performance",
        f"Nodes register through `POST /nodes/register` in bursts of {', '.join(labels)} with 20 requests in flight. "
        "Sizes are cumulative: each burst registers into a database that already holds the previous ones.",
        body,
        charts,
        data,
    )


def heartbeat() -> None:
    data = load("heartbeat")
    if not data:
        return
    rows = data["results"]
    body = table(
        [
            "heartbeats",
            "nodes",
            "success",
            "req/s",
            "p50 ms",
            "p95 ms",
            "p99 ms",
            "coord CPU %",
            "RSS MiB after",
        ],
        [
            [
                r["heartbeats"],
                r["nodes_sending"],
                f"{r['success_rate'] * 100:.1f} %",
                r["throughput_rps"],
                r["p50_ms"],
                r["p95_ms"],
                r["p99_ms"],
                r["coordinator_cpu_percent"],
                r["coordinator_rss_mib_after"],
            ]
            for r in rows
        ],
    )
    single = data["single_node_baseline"]
    body += (
        f"\n\nUncontended baseline (one node, 100 sequential heartbeats): p50 {single['p50_ms']} ms, "
        f"p95 {single['p95_ms']} ms, {single['throughput_rps']} req/s. Rows persisted to PostgreSQL by the whole run: "
        f"{data['heartbeat_rows_persisted']} (heartbeats are sampled to the database, not stored one for one)."
    )
    labels = [str(r["heartbeats"]) for r in rows]
    charts = {
        "heartbeat-throughput": bar_chart(
            "Heartbeat throughput",
            labels,
            {"requests per second": [r["throughput_rps"] for r in rows]},
            "requests / second",
        ),
        "heartbeat-latency": bar_chart(
            "Heartbeat latency under load (100 nodes in parallel)",
            labels,
            {"p50": [r["p50_ms"] for r in rows], "p95": [r["p95_ms"] for r in rows]},
            "milliseconds",
        ),
    }
    write(
        "heartbeat",
        "Heartbeat performance",
        "A fleet of 100 registered nodes sends ordered heartbeats (one chain per node, all chains in parallel) through "
        "`POST /nodes/heartbeat`: totals of " + ", ".join(labels) + ".",
        body,
        charts,
        data,
    )


def scheduling() -> None:
    data = load("scheduling")
    if not data:
        return
    rows = data["results"]
    body = table(
        [
            "tasks",
            "nodes",
            "submit req/s",
            "submit p95 ms",
            "placed",
            "drain s",
            "placements/s",
            "queue-to-placement p50 ms",
            "p95 ms",
            "decision avg ms",
            "decision p95 ms",
            "feasible nodes (avg)",
            "us per candidate",
            "coord CPU %",
        ],
        [
            [
                r["tasks"],
                r["nodes"],
                r["submit"]["throughput_rps"],
                r["submit"]["p95_ms"],
                f"{r['placed']}/{r['tasks']}",
                r["drain_seconds"],
                r["placements_per_second"],
                r["queue_to_placement_p50_ms"],
                r["queue_to_placement_p95_ms"],
                r["decision_avg_ms"],
                r["decision_p95_ms"],
                r["avg_feasible_candidates"],
                r["per_candidate_us"],
                r["coordinator_cpu_percent"],
            ]
            for r in rows
        ],
    )
    labels = [str(r["tasks"]) for r in rows]
    charts = {
        "scheduling-throughput": bar_chart(
            "Scheduling throughput",
            labels,
            {
                "placements / second": [r["placements_per_second"] for r in rows],
                "submissions / second": [r["submit"]["throughput_rps"] for r in rows],
            },
            "per second",
        ),
        "scheduling-latency": bar_chart(
            "Queue-to-placement latency",
            labels,
            {
                "p50": [r["queue_to_placement_p50_ms"] for r in rows],
                "p95": [r["queue_to_placement_p95_ms"] for r in rows],
            },
            "milliseconds",
        ),
        "scheduling-decision": bar_chart(
            "Placement decision time (filters, scoring, selection)",
            labels,
            {
                "avg": [r["decision_avg_ms"] for r in rows],
                "p95": [r["decision_p95_ms"] for r in rows],
            },
            "milliseconds",
        ),
    }
    write(
        "scheduling",
        "Scheduler performance",
        f"Tasks are submitted through `POST /tasks` (50 in flight) to a cluster of {rows[0]['nodes']} live nodes while the real "
        f"scheduling loop runs (interval {data['scheduler_interval_seconds']} s, batch {data['scheduler_batch_size']}). "
        "Queue-to-placement is `placement_history.decided_at - tasks.created_at` for each task. "
        "The algorithm alone, without database, is in [scheduler-algorithm.md](scheduler-algorithm.md).",
        body,
        charts,
        data,
    )


def dashboard() -> None:
    data = load("dashboard")
    if not data:
        return
    one = {r["endpoint"]: r for r in data["results"] if r["concurrency"] == 1}
    ten = {r["endpoint"]: r for r in data["results"] if r["concurrency"] == 10}
    body = (
        f"Dataset: {data['dataset']['tasks']} tasks and {data['dataset']['nodes']} nodes. 100 requests per cell.\n\n"
        + table(
            [
                "endpoint",
                "1 client p50 ms",
                "1 client p95 ms",
                "10 clients p50 ms",
                "10 clients p95 ms",
                "10 clients req/s",
                "errors",
            ],
            [
                [
                    e,
                    one[e]["p50_ms"],
                    one[e]["p95_ms"],
                    ten[e]["p50_ms"],
                    ten[e]["p95_ms"],
                    ten[e]["throughput_rps"],
                    one[e]["failures"] + ten[e]["failures"],
                ]
                for e in one
            ],
        )
    )
    pages = load("dashboard-pages")
    extra = ""
    if pages:
        extra = (
            "\n\nBrowser page readiness (Playwright, production build, median of 5 warm loads; budgets: dashboard 2000 ms, others 500 ms):\n\n"
            + table(
                ["page", "median ms", "samples ms", "budget ms", "within budget"],
                [
                    [
                        p["page"],
                        p["median_ms"],
                        p["samples"],
                        p["budget_ms"],
                        "yes" if p["median_ms"] < p["budget_ms"] else "no",
                    ]
                    for p in pages["pages"]
                ],
            )
        )
    names = list(one)
    short = [n.replace("GET ", "") for n in names]
    charts = {
        "dashboard-api-latency": bar_chart(
            "Dashboard read latency (p95)",
            [s[:22] for s in short],
            {
                "1 client": [one[n]["p95_ms"] for n in names],
                "10 clients": [ten[n]["p95_ms"] for n in names],
            },
            "milliseconds",
            width=900,
        )
    }
    write(
        "dashboard",
        "Dashboard performance",
        "The reads the console polls, measured on the data the scheduling benchmark left behind.",
        body + extra,
        charts,
        data,
    )


def cluster() -> None:
    data = load("cluster")
    if not data:
        return
    polling = data["polling"]
    body = (
        f"Workload for {data['duration_seconds']} s: {data['fleet']} nodes heartbeating every {data['heartbeat_period_seconds']} s "
        f"({data['fleet'] / data['heartbeat_period_seconds']:.0f} heartbeats/s offered), {data['submit_rate_per_second']:.0f} task "
        f"submissions/s, {data['dashboard_pollers']} dashboard sessions polling summary, nodes and tasks every second. "
        f"Tasks created: {data['tasks_total']}; queue backlog five seconds after the load stopped: {data['queue_backlog_at_end']}. "
        f"Coordinator average CPU {data['coordinator_cpu_percent']} % of one core, RSS {data['coordinator_rss_mib']} MiB.\n\n"
        + table(
            ["traffic", "requests", "success", "req/s", "p50 ms", "p95 ms", "p99 ms"],
            [
                [
                    name,
                    s["requests"],
                    f"{s['success_rate'] * 100:.1f} %",
                    s["throughput_rps"],
                    s["p50_ms"],
                    s["p95_ms"],
                    s["p99_ms"],
                ]
                for name, s in {
                    "heartbeats": data["heartbeats"],
                    "task submissions": data["submissions"],
                    "dashboard: summary": polling["summary"],
                    "dashboard: nodes": polling["nodes"],
                    "dashboard: tasks": polling["tasks"],
                }.items()
            ],
        )
    )
    series = {
        "heartbeats": data["heartbeats"],
        "submissions": data["submissions"],
        "summary": polling["summary"],
        "nodes": polling["nodes"],
        "tasks": polling["tasks"],
    }
    charts = {
        "cluster-latency": bar_chart(
            "Mixed workload latency by traffic class",
            list(series),
            {
                "p50": [s["p50_ms"] for s in series.values()],
                "p95": [s["p95_ms"] for s in series.values()],
            },
            "milliseconds",
        )
    }
    write(
        "cluster",
        "Cluster performance",
        "A realistic mixed load on one coordinator.",
        body,
        charts,
        data,
    )


def execution() -> None:
    data = load("execution")
    if not data:
        return
    rows = data["results"]
    body = f"Engine: **{data['engine']}**. {data['note']}\n\n" + table(
        [
            "concurrent tasks",
            "agents",
            "succeeded",
            "failed",
            "success rate",
            "peak running",
            "makespan s",
            "queue-to-placement p50 ms",
            "placement-to-start p50 ms",
            "placement-to-start p95 ms",
            "run p50 s",
        ],
        [
            [
                r["concurrent_tasks"],
                r["agents"],
                r["succeeded"],
                r["failed"],
                f"{r['success_rate'] * 100:.1f} %",
                r["peak_running"],
                r["makespan_seconds"],
                r["queue_to_placement_p50_ms"],
                r["placement_to_start_p50_ms"],
                r["placement_to_start_p95_ms"],
                r["run_duration_p50_seconds"],
            ]
            for r in rows
        ],
    )
    labels = [str(r["concurrent_tasks"]) for r in rows]
    charts = {
        "execution-start-latency": bar_chart(
            "Placement-to-start latency",
            labels,
            {
                "p50": [r["placement_to_start_p50_ms"] for r in rows],
                "p95": [r["placement_to_start_p95_ms"] for r in rows],
            },
            "milliseconds",
        ),
        "execution-makespan": bar_chart(
            "Time to run the whole batch",
            labels,
            {"makespan": [r["makespan_seconds"] for r in rows]},
            "seconds",
        ),
    }
    write(
        "execution",
        "Execution performance",
        "Batches of tasks that each run a short Python program, executed by real agent processes.",
        body,
        charts,
        data,
    )


def scheduler_algorithm() -> None:
    data = load("scheduler-algorithm")
    if not data:
        return
    rows = data["results"]
    body = table(
        ["nodes", "feasible", "mean ms", "p50 ms", "p95 ms", "max ms", "us per node"],
        [
            [
                r["nodes"],
                r["feasible"],
                r["mean_ms"],
                r["p50_ms"],
                r["p95_ms"],
                r["max_ms"],
                r["per_node_us"],
            ]
            for r in rows
        ],
    )
    labels = [str(r["nodes"]) for r in rows]
    charts = {
        "scheduler-algorithm": bar_chart(
            "Placement decision time by cluster size (in process)",
            labels,
            {"mean": [r["mean_ms"] for r in rows], "p95": [r["p95_ms"] for r in rows]},
            "milliseconds",
        )
    }
    data.setdefault(
        "environment",
        {
            "os": data["machine"],
            "cpu_logical": "?",
            "ram_total_gib": "?",
            "ram_available_gib_at_start": "?",
            "python": data["python"],
            "note": "pure in-process measurement, no database",
        },
    )
    data["suite"] = "scheduler"
    write(
        "scheduler-algorithm",
        "Scheduler algorithm performance",
        "Pure in-process `DefaultPlacementEngine.decide` for a mixed fleet.",
        body,
        charts,
        data,
    )


def main() -> None:
    for build in (
        registration,
        heartbeat,
        scheduling,
        dashboard,
        cluster,
        execution,
        scheduler_algorithm,
    ):
        build()


if __name__ == "__main__":
    main()
