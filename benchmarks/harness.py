"""Shared machinery for the system benchmarks: a real coordinator process, a load client, statistics, charts.

The coordinator runs as its own operating-system process (`python -m nexora_coordinator`) on loopback against a
throwaway PostgreSQL database and a prefixed Redis keyspace, so latency includes real HTTP, real JSON, real SQL and
real Redis, and its memory and CPU can be read from the process. The load generator is a separate Python process
(this one); on a single machine the two compete for CPU, which the reports say.

Needs NEXORA_TEST_DATABASE_URL (a maintenance database URL) and NEXORA_TEST_REDIS_URL.
"""

import asyncio
import contextlib
import json
import math
import os
import platform
import socket
import statistics
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import psutil
import redis.asyncio as aioredis

ROOT = Path(__file__).resolve().parents[1]
REPORTS = Path(__file__).resolve().parent / "reports"
JOIN_TOKEN = "dmj_" + "bench" * 8
OPERATOR_TOKEN = "dmo_" + "bench" * 8


def percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, max(0, math.ceil(fraction * len(sorted_values)) - 1))
    return sorted_values[index]


@dataclass
class Samples:
    """Latencies (milliseconds) and outcomes of one load phase."""

    latencies_ms: list[float] = field(default_factory=list)
    failures: int = 0
    statuses: dict[int, int] = field(default_factory=dict)
    wall_seconds: float = 0.0

    @property
    def total(self) -> int:
        return len(self.latencies_ms) + self.failures

    def summary(self) -> dict[str, Any]:
        ordered = sorted(self.latencies_ms)
        ok = len(ordered)
        return {
            "requests": self.total,
            "success_rate": round(ok / self.total, 4) if self.total else 0.0,
            "failures": self.failures,
            "throughput_rps": round(self.total / self.wall_seconds, 1)
            if self.wall_seconds
            else 0.0,
            "mean_ms": round(statistics.fmean(ordered), 2) if ordered else 0.0,
            "p50_ms": round(percentile(ordered, 0.50), 2),
            "p95_ms": round(percentile(ordered, 0.95), 2),
            "p99_ms": round(percentile(ordered, 0.99), 2),
            "max_ms": round(ordered[-1], 2) if ordered else 0.0,
            "wall_seconds": round(self.wall_seconds, 2),
        }


def environment() -> dict[str, Any]:
    memory = psutil.virtual_memory()
    return {
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python": platform.python_version(),
        "cpu_logical": psutil.cpu_count(logical=True),
        "cpu_physical": psutil.cpu_count(logical=False),
        "ram_total_gib": round(memory.total / 2**30, 1),
        "ram_available_gib_at_start": round(memory.available / 2**30, 2),
        "note": "load generator and coordinator share this machine",
    }


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class Coordinator:
    """A coordinator process on its own database; `async with Coordinator(...) as coordinator:`."""

    def __init__(self, label: str, **settings: Any) -> None:
        self.label = label
        self.settings = settings
        self.port = free_port()
        self.database = f"nexora_bench_{uuid4().hex[:8]}"
        self.prefix = f"bench-{uuid4().hex[:6]}:"
        self._admin = os.environ["NEXORA_TEST_DATABASE_URL"].replace(
            "postgresql+asyncpg://", "postgresql://"
        )
        self._redis_url = os.environ["NEXORA_TEST_REDIS_URL"]
        self._process: subprocess.Popen[bytes] | None = None
        self._log = None
        self.client: httpx.AsyncClient | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def operator(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {OPERATOR_TOKEN}"}

    @property
    def join(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {JOIN_TOKEN}"}

    async def __aenter__(self) -> "Coordinator":
        connection = await asyncpg.connect(self._admin)
        try:
            await connection.execute(f'CREATE DATABASE "{self.database}"')
        finally:
            await connection.close()
        base = self._admin.rsplit("/", 1)[0]
        env = {
            **os.environ,
            "NEXORA_APP_ENV": "test",
            "NEXORA_LOG_LEVEL": "WARNING",
            "NEXORA_DATABASE_URL": f"{base}/{self.database}".replace(
                "postgresql://", "postgresql+asyncpg://"
            ),
            "NEXORA_REDIS_URL": self._redis_url,
            "NEXORA_REDIS_KEY_PREFIX": self.prefix,
            "NEXORA_SECRET_KEY": "bench-secret-" + "k" * 40,
            "NEXORA_AUTH_JOIN_TOKEN": JOIN_TOKEN,
            "NEXORA_AUTH_OPERATOR_TOKEN": OPERATOR_TOKEN,
            "NEXORA_HTTP_HOST": "127.0.0.1",
            "NEXORA_HTTP_PORT": str(self.port),
            "NEXORA_LIVENESS_OFFLINE_AFTER_SECONDS": "3600",
            "NEXORA_SCHEDULER_REQUIRE_CONTAINER_RUNTIME": "false",
            "NEXORA_SCHEDULER_OVERLOAD_THRESHOLD_PERCENT": "100",
            "NEXORA_HTTP_MAX_BODY_BYTES": "1048576",
            **{f"NEXORA_{key.upper()}": str(value) for key, value in self.settings.items()},
        }
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT / "coordinator",
            env=env,
            check=True,
            capture_output=True,
        )
        REPORTS.mkdir(parents=True, exist_ok=True)
        self._log = (REPORTS / f".coordinator-{self.label}.log").open("wb")  # type: ignore[assignment]
        self._process = subprocess.Popen(
            [sys.executable, "-m", "nexora_coordinator"],
            env=env,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        self.client = httpx.AsyncClient(
            base_url=self.url,
            timeout=60,
            limits=httpx.Limits(max_connections=200, max_keepalive_connections=100),
        )
        for _ in range(300):
            with contextlib.suppress(httpx.HTTPError):
                if (await self.client.get("/health")).status_code == 200:
                    return self
            await asyncio.sleep(0.2)
        raise RuntimeError("the coordinator did not become healthy")

    async def __aexit__(self, *_: object) -> None:
        if self.client is not None:
            await self.client.aclose()
        if self._process is not None:
            self._process.terminate()
            try:
                self._process.wait(20)
            except subprocess.TimeoutExpired:
                self._process.kill()
        if self._log is not None:
            self._log.close()  # type: ignore[attr-defined]
        connection = await asyncpg.connect(self._admin)
        try:
            await connection.execute(f'DROP DATABASE IF EXISTS "{self.database}" WITH (FORCE)')
        finally:
            await connection.close()
        redis = aioredis.Redis.from_url(self._redis_url)
        async for key in redis.scan_iter(match=f"{self.prefix}*"):
            await redis.delete(key)
        await redis.aclose()

    def process(self) -> psutil.Process:
        assert self._process is not None
        return psutil.Process(self._process.pid)

    def rss_mib(self) -> float:
        return round(sum(p.memory_info().rss for p in process_tree(self.process())) / 2**20, 1)

    async def sql(self, statement: str) -> list[Any]:
        base = self._admin.rsplit("/", 1)[0]
        connection = await asyncpg.connect(f"{base}/{self.database}")
        try:
            return list(await connection.fetch(statement))
        finally:
            await connection.close()


def process_tree(process: psutil.Process) -> list[psutil.Process]:
    """The process and its children (on Windows a virtualenv launcher starts the real interpreter as a child)."""
    with contextlib.suppress(psutil.Error):
        return [process, *process.children(recursive=True)]
    return [process]


def tree_cpu_seconds(process: psutil.Process) -> float:
    total = 0.0
    for member in process_tree(process):
        with contextlib.suppress(psutil.Error):
            times = member.cpu_times()
            total += times.user + times.system
    return total


class CpuMeter:
    """Average CPU use of the coordinator process (percent of one core) between `start` and `stop`."""

    def __init__(self, process: psutil.Process) -> None:
        self._process = process
        self._start = 0.0
        self._clock = 0.0

    def start(self) -> None:
        self._start = tree_cpu_seconds(self._process)
        self._clock = time.perf_counter()

    def stop(self) -> float:
        used = tree_cpu_seconds(self._process) - self._start
        elapsed = max(time.perf_counter() - self._clock, 1e-9)
        return round(100 * used / elapsed, 1)


async def run_load(
    operations: list[Callable[[], Awaitable[httpx.Response]]],
    concurrency: int,
    ok: tuple[int, ...] = (200, 201),
) -> Samples:
    """Run all operations with at most `concurrency` in flight, timing each one."""
    samples = Samples()
    semaphore = asyncio.Semaphore(concurrency)

    async def one(operation: Callable[[], Awaitable[httpx.Response]]) -> None:
        async with semaphore:
            started = time.perf_counter()
            try:
                response = await operation()
            except httpx.HTTPError:
                samples.failures += 1
                return
            elapsed = (time.perf_counter() - started) * 1000
            samples.statuses[response.status_code] = (
                samples.statuses.get(response.status_code, 0) + 1
            )
            if response.status_code in ok:
                samples.latencies_ms.append(elapsed)
            else:
                samples.failures += 1

    started = time.perf_counter()
    await asyncio.gather(*(one(operation) for operation in operations))
    samples.wall_seconds = time.perf_counter() - started
    return samples


def register_body(
    index: int, cores: int = 8, ram_mib: int = 16384, gpu: bool = False
) -> dict[str, Any]:
    return {
        "machine_id": f"bench-machine-{index:06d}-{uuid4().hex[:8]}",
        "hostname": f"bench-node-{index:05d}",
        "ip_address": f"10.{(index >> 8) & 255}.{index & 255}.10",
        "os_type": ("linux", "windows", "macos")[index % 3],
        "os_version": "bench",
        "arch": "x86_64",
        "cpu_cores": cores,
        "ram_total_mib": ram_mib,
        "gpu_present": gpu,
        "gpu_model": "RTX 4090" if gpu else None,
        "docker_available": True,
        "agent_version": "0.1.0",
    }


@dataclass
class BenchNode:
    id: str
    token: str
    session: str
    sequence: int = 0


async def register_nodes(
    coordinator: Coordinator, count: int, concurrency: int = 20, **spec: Any
) -> tuple[Samples, list[BenchNode]]:
    assert coordinator.client is not None
    client = coordinator.client
    nodes: list[BenchNode] = []

    def make(index: int) -> Callable[[], Awaitable[httpx.Response]]:
        async def call() -> httpx.Response:
            response = await client.post(
                "/nodes/register", json=register_body(index, **spec), headers=coordinator.join
            )
            if response.status_code in (200, 201):
                body = response.json()
                nodes.append(BenchNode(body["node"]["id"], body["node_token"], str(uuid4())))
            return response

        return call

    samples = await run_load([make(i) for i in range(count)], concurrency)
    return samples, nodes


def heartbeat_body(node: BenchNode, cpu: float = 20.0, ram: float = 40.0) -> dict[str, Any]:
    node.sequence += 1
    return {
        "node_id": node.id,
        "session_id": node.session,
        "sequence": node.sequence,
        "cpu_usage_percent": cpu,
        "ram_usage_percent": ram,
        "gpu_usage_percent": None,
        "disk_usage_percent": 50.0,
        "docker_available": True,
        "active_tasks": [],
    }


async def send_heartbeat(coordinator: Coordinator, node: BenchNode) -> httpx.Response:
    assert coordinator.client is not None
    return await coordinator.client.post(
        "/nodes/heartbeat",
        json=heartbeat_body(node),
        headers={"Authorization": f"Bearer {node.token}"},
    )


def task_body(index: int, **resources: Any) -> dict[str, Any]:
    return {
        "name": f"bench-task-{index:06d}",
        "image": "python:3.12-alpine",
        "command": ["python", "-c", "print('bench')"],
        "required_resources": {"cpu_cores": 0.05, "memory_mib": 16, **resources},
        "timeout_seconds": 600,
    }


async def wait_for(
    probe: Callable[[], Awaitable[bool]], timeout: float, interval: float = 0.5
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await probe():
            return True
        await asyncio.sleep(interval)
    return False


def save_json(name: str, data: dict[str, Any]) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"{name}.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


async def stream_progress(label: str) -> AsyncIterator[None]:
    print(label, flush=True)
    yield
