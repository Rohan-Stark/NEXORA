"""Placement engine benchmark: decision latency for 10, 50, 100 and 500 nodes.

Pure in-process measurement of `DefaultPlacementEngine.decide` (filters, scoring, selection and the
explanation); it does not touch PostgreSQL or Redis, so the numbers isolate the algorithm.

    python benchmarks/scheduler_benchmark.py                # table on stdout
    python benchmarks/scheduler_benchmark.py --json out.json
"""

import argparse
import json
import platform
import random
import statistics
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_DNS, uuid5

from nexora_coordinator.domain.capacity import NodeFacts, Reserved
from nexora_coordinator.domain.enums import NodeStatus, OsType
from nexora_coordinator.services.scheduler.models import (
    NodeLoadSnapshot,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
    TaskRequirement,
)
from nexora_coordinator.services.scheduler.placement_engine import DefaultPlacementEngine

SIZES = (10, 50, 100, 500)
_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


def make_nodes(count: int, seed: int = 7) -> list[NodeSnapshot]:
    """A mixed fleet: mostly Linux, some Windows and macOS, one node in six with a GPU."""
    rng = random.Random(seed)  # noqa: S311 - reproducible data, not security
    nodes: list[NodeSnapshot] = []
    for index in range(count):
        os_type = rng.choices([OsType.LINUX, OsType.WINDOWS, OsType.MACOS], weights=[6, 2, 2])[0]
        gpu = "RTX 4090" if index % 6 == 0 else None
        cores = rng.choice([4, 8, 16, 32])
        ram = cores * 2048
        reserved_cpu = rng.choice([0, 0, 1, 2, 4])
        nodes.append(
            NodeSnapshot(
                node_id=uuid5(NAMESPACE_DNS, f"bench-{index}"),
                hostname=f"node-{index:04d}",
                facts=NodeFacts(NodeStatus.ONLINE, True, os_type, cores, ram, gpu is not None, gpu),
                reserved=Reserved(Decimal(reserved_cpu), reserved_cpu * 1024, False, reserved_cpu),
                load=NodeLoadSnapshot(
                    cpu_usage_percent=rng.uniform(2, 85),
                    ram_usage_percent=rng.uniform(10, 80),
                    gpu_usage_percent=rng.uniform(0, 60) if gpu else None,
                    running_tasks=reserved_cpu,
                    queue_depth=0,
                    health_state=NodeStatus.ONLINE,
                    last_heartbeat_at=_EPOCH - timedelta(seconds=rng.uniform(0, 8)),
                    heartbeat_age_seconds=rng.uniform(0, 8),
                ),
                registered_at=_EPOCH + timedelta(seconds=index),
            )
        )
    return nodes


def measure(nodes: int, iterations: int) -> dict[str, Any]:
    engine = DefaultPlacementEngine()
    policy = SchedulingPolicy()
    fleet = make_nodes(nodes)
    request = PlacementRequest(
        None, "bench", TaskRequirement(cpu_cores=Decimal(2), memory_mib=2048)
    )
    for _ in range(max(3, iterations // 20)):  # warm up
        engine.decide(request, fleet, policy)
    samples: list[float] = []
    feasible = 0
    for _ in range(iterations):
        started = time.perf_counter()
        result = engine.decide(request, fleet, policy)
        samples.append((time.perf_counter() - started) * 1000)
        feasible = len(result.feasible)
    ordered = sorted(samples)
    return {
        "nodes": nodes,
        "iterations": iterations,
        "feasible": feasible,
        "mean_ms": round(statistics.fmean(samples), 3),
        "p50_ms": round(ordered[len(ordered) // 2], 3),
        "p95_ms": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))], 3),
        "max_ms": round(ordered[-1], 3),
        "per_node_us": round(statistics.fmean(samples) * 1000 / nodes, 2),
    }


def run(sizes: tuple[int, ...] = SIZES, iterations: int = 200) -> dict[str, Any]:
    return {
        "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.machine()}",
        "results": [measure(size, iterations) for size in sizes],
    }


def render(report: dict[str, Any]) -> str:
    lines = [
        f"Python {report['python']} on {report['machine']}",
        "",
        "| nodes | feasible | mean ms | p50 ms | p95 ms | max ms | us/node |",
        "|------:|---------:|--------:|-------:|-------:|-------:|--------:|",
    ]
    for row in report["results"]:
        lines.append(
            f"| {row['nodes']} | {row['feasible']} | {row['mean_ms']} | {row['p50_ms']} | "
            f"{row['p95_ms']} | {row['max_ms']} | {row['per_node_us']} |"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=200)
    parser.add_argument("--json", help="also write the report to this file")
    args = parser.parse_args()
    report = run(iterations=args.iterations)
    print(render(report))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)


if __name__ == "__main__":
    main()
