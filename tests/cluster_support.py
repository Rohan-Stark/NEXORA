"""Building blocks for the whole-system e2e and fault-injection suites.

A `Cluster` is a real coordinator (uvicorn on loopback, real PostgreSQL and Redis, the real scheduler and liveness
loops on the system clock) plus any number of real `python -m nexora_agent` processes. Timeouts are shortened so
failover happens in seconds instead of minutes; nothing is mocked.
"""

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

from agent_process import AgentProcess
from live_coordinator import LiveCoordinator
from support import RegisteredNode, Stack

# Short enough for tests, still within the coordinator's own invariants (offline > persist + heartbeat).
FAST_SETTINGS: dict[str, Any] = {
    "agent_heartbeat_interval_seconds": 1,
    "liveness_persist_interval_seconds": 1,
    "liveness_offline_after_seconds": 6,
    "liveness_sweep_interval_seconds": 1.0,
    "failover_interval_seconds": 1.0,
    "failover_heartbeat_timeout_seconds": 4,
    "failover_running_grace_seconds": 4,
    "failover_exclusion_seconds": 300,
    "tasks_node_lost_grace_seconds": 4,
    "scheduler_interval_seconds": 0.3,
    "scheduler_require_container_runtime": False,
    "scheduler_overload_threshold_percent": 100,
}

FINISHED = ("success", "failed")

ClusterFactory = Callable[..., Awaitable["Cluster"]]


async def eventually(
    probe: Callable[[], Any],
    what: str,
    timeout: float = 40.0,
    agents: tuple[AgentProcess, ...] = (),
    interval: float = 0.15,
) -> Any:
    """Poll until `probe` returns something truthy; failures include the agents' recent output."""
    deadline = time.monotonic() + timeout
    while True:
        value = probe()
        if asyncio.iscoroutine(value):
            value = await value
        if value:
            return value
        if time.monotonic() > deadline:
            tails = "\n".join(f"--- {a.name}\n{a.output()[-1500:]}" for a in agents)
            raise AssertionError(f"timed out after {timeout:.0f}s waiting for {what}\n{tails}")
        await asyncio.sleep(interval)


class VirtualNode:
    """A node that speaks the real registration and heartbeat API but runs no tasks (used for hardware the
    development machine lacks, such as a GPU). It heartbeats until stopped, exactly as an idle agent would."""

    def __init__(self, stack: Stack, node: RegisteredNode, **metrics: Any) -> None:
        self.stack = stack
        self.node = node
        self.metrics = metrics
        self._sequence = 0
        self._task: asyncio.Task[None] | None = None

    @property
    def id(self) -> UUID:
        return self.node.id

    async def beat(self) -> None:
        self._sequence += 1
        response = await self.stack.heartbeat(self.node, sequence=self._sequence, **self.metrics)
        assert response.status_code == 200, response.text

    async def _loop(self) -> None:
        while True:
            await self.beat()
            await asyncio.sleep(0.5)

    async def start(self) -> None:
        await self.beat()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None


class Cluster:
    def __init__(self, stack: Stack, live: LiveCoordinator, tmp_path: Path) -> None:
        self.stack = stack
        self.live = live
        self.tmp_path = tmp_path
        self.agents: list[AgentProcess] = []
        self.virtual: list[VirtualNode] = []
        self._stop = asyncio.Event()
        self._background: list[asyncio.Task[None]] = []

    @property
    def url(self) -> str:
        return self.live.url

    async def start(self) -> None:
        await self.live.start()
        container = self.stack.container
        self._background = [
            asyncio.create_task(container.scheduler.run(self._stop)),
            asyncio.create_task(container.sweeper.run(self._stop)),
        ]

    async def stop(self) -> None:
        for agent in self.agents:
            agent.kill()
        for node in self.virtual:
            await node.stop()
        self._stop.set()
        self.stack.container.scheduler.wake()
        for task in self._background:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(task, 15)
        await self.live.stop()

    def new_agent(self, name: str, url: str | None = None, **env: str) -> AgentProcess:
        agent = AgentProcess(
            url or self.url, self.tmp_path / name, name=name, separate_machine=True, **env
        )
        (self.tmp_path / name).mkdir(parents=True, exist_ok=True)
        self.agents.append(agent)
        return agent

    async def start_agent(
        self, name: str, url: str | None = None, **env: str
    ) -> tuple[AgentProcess, dict[str, Any]]:
        """Start an agent process and wait until the coordinator shows it online."""
        agent = self.new_agent(name, url, **env)
        agent.start()
        node = await eventually(
            lambda: self._online_node(name), f"{name} to register and be online", agents=(agent,)
        )
        return agent, node

    async def add_virtual_node(self, machine: str, **register: Any) -> VirtualNode:
        node = await self.stack.register(machine, **register)
        virtual = VirtualNode(self.stack, node, cpu_usage_percent=10.0, ram_usage_percent=30.0)
        await virtual.start()
        self.virtual.append(virtual)
        return virtual

    async def nodes(self) -> list[dict[str, Any]]:
        response = await self.stack.client.get("/nodes", headers=self.stack.operator)
        return list(response.json()["items"])

    async def _online_node(self, hostname: str) -> dict[str, Any] | None:
        for node in await self.nodes():
            if node["hostname"] == hostname and node["status"] == "online":
                return node
        return None

    async def submit(self, **overrides: Any) -> UUID:
        # Small by default: the development machine may have little free memory, and the scheduler is right to
        # refuse tasks that do not fit. Tests that exercise capacity pass their own resources.
        overrides.setdefault("required_resources", {"cpu_cores": 0.1, "memory_mib": 16})
        return await self.stack.submit_ok(**overrides)

    async def task(self, task_id: UUID) -> dict[str, Any]:
        return await self.stack.get_task(task_id)

    async def wait_status(
        self,
        task_id: UUID,
        statuses: tuple[str, ...],
        timeout: float = 40.0,
        agents: tuple[AgentProcess, ...] = (),
    ) -> dict[str, Any]:
        async def probe() -> dict[str, Any] | None:
            task = await self.task(task_id)
            return task if task["status"] in statuses else None

        return dict(await eventually(probe, f"task {task_id} to be {statuses}", timeout, agents))

    async def logs(self, task_id: UUID, **params: Any) -> list[dict[str, Any]]:
        response = await self.stack.client.get(
            f"/tasks/{task_id}/logs", headers=self.stack.operator, params=params
        )
        assert response.status_code == 200, response.text
        return list(response.json()["entries"])

    async def history(self, **params: Any) -> list[dict[str, Any]]:
        response = await self.stack.client.get(
            "/scheduler/history", headers=self.stack.operator, params=params
        )
        assert response.status_code == 200, response.text
        return list(response.json()["items"])


def python_task(code: str, **overrides: Any) -> dict[str, Any]:
    """Task payload overrides that run a short Python program."""
    return {"command": ["python", "-c", code], **overrides}


class FaultProxy:
    """A TCP forwarder in front of the coordinator that can pass traffic, swallow it (the peer sees a hang) or
    reset connections, to inject network faults between a real agent and a real coordinator."""

    def __init__(self, target_port: int) -> None:
        self.target_port = target_port
        self.port = 0
        self.mode = "pass"
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self.set_mode("pass")
        self.drop_connections()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        if mode != "pass":
            self.drop_connections()  # established keep-alive connections must feel the fault too

    def drop_connections(self) -> None:
        for writer in list(self._writers):
            writer.close()
        self._writers.clear()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        try:
            if self.mode == "reset":
                return
            if self.mode == "blackhole":
                while await reader.read(65536):
                    pass
                return
            upstream_reader, upstream_writer = await asyncio.open_connection(
                "127.0.0.1", self.target_port
            )
            self._writers.add(upstream_writer)
            await asyncio.gather(
                self._pipe(reader, upstream_writer), self._pipe(upstream_reader, writer)
            )
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()

    @staticmethod
    async def _pipe(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
        try:
            while data := await source.read(65536):
                sink.write(data)
                await sink.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            sink.close()


async def until_async(
    predicate: Callable[[], Awaitable[bool]], what: str, timeout: float = 30.0
) -> None:
    await eventually(predicate, what, timeout)
