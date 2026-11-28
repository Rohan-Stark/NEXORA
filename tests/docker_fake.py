"""An in-memory container runtime for tests.

`FakeDockerClient` implements the same `DockerClient` interface the agent uses for Docker, but its
"containers" are behaviours: by default a container runs its command as a real local subprocess, so
output, exit codes and timing are real while no Docker daemon is needed. Faults (pull errors, a daemon
that goes away, broken log streams, containers that refuse to die) are switches on the object.
"""

import asyncio
import contextlib
import os
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta

from nexora_agent.execution.docker.docker_client import DockerClient, LogStreamName
from nexora_agent.execution.docker.errors import (
    ContainerNotFound,
    DockerError,
    DockerUnavailable,
    ImageNotFound,
    ImagePullError,
)
from nexora_agent.execution.docker.models import (
    ContainerInfo,
    ContainerSpec,
    ImageInfo,
    LogFrame,
    ResourceInfo,
    RuntimeInfo,
)
from nexora_agent.execution.monitoring.container_metrics import ContainerStats

_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
Behavior = Callable[["FakeContainer"], Awaitable[int]]


class FakeContainer:
    def __init__(self, container_id: str, spec: ContainerSpec, client: "FakeDockerClient") -> None:
        self.id = container_id
        self.spec = spec
        self.client = client
        self.status = "created"
        self.exit_code: int | None = None
        self.oom = False
        self.frames: list[tuple[str, datetime, bytes]] = []
        self.done = asyncio.Event()
        self.stop_requested = asyncio.Event()
        self.task: asyncio.Task[None] | None = None
        self.created_at = datetime.now(UTC)
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None

    def write(self, stream: LogStreamName, text: str) -> None:
        stamp = _EPOCH + timedelta(microseconds=next(self.client.ticks))
        self.frames.append((stream, stamp, (text + "\n").encode()))

    def finish(self, code: int) -> None:
        if self.done.is_set():
            return
        self.exit_code = 137 if self.oom else code
        self.status = "exited"
        self.finished_at = datetime.now(UTC)
        self.done.set()

    @property
    def running(self) -> bool:
        return self.status == "running"


async def run_command(container: FakeContainer) -> int:
    """Run the container's command as a local subprocess (`python` means this interpreter)."""
    command = list(container.spec.command or [])
    if not command:
        container.write("stdout", "default command")
        return 0
    if command[0] in ("python", "python3"):
        command[0] = sys.executable
    environment = {**os.environ, **container.spec.environment}
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
    )

    async def pump(reader: asyncio.StreamReader | None, stream: LogStreamName) -> None:
        assert reader is not None
        while line := await reader.readline():
            container.write(stream, line.decode(errors="replace").rstrip("\r\n"))

    pumps = [
        asyncio.create_task(pump(process.stdout, "stdout")),
        asyncio.create_task(pump(process.stderr, "stderr")),
    ]
    waiter = asyncio.create_task(process.wait())
    stopper = asyncio.create_task(container.stop_requested.wait())
    await asyncio.wait({waiter, stopper}, return_when=asyncio.FIRST_COMPLETED)
    stopped = stopper.done() and not waiter.done()
    if stopped:
        process.kill()
        await process.wait()
    stopper.cancel()
    await asyncio.gather(*pumps, return_exceptions=True)
    return 137 if stopped else int(process.returncode or 0)


def exit_with(code: int, stdout: Sequence[str] = (), stderr: Sequence[str] = ()) -> Behavior:
    async def behavior(container: FakeContainer) -> int:
        for line in stdout:
            container.write("stdout", line)
        for line in stderr:
            container.write("stderr", line)
        return code

    return behavior


async def run_until_stopped(container: FakeContainer) -> int:
    container.write("stdout", "working")
    await container.stop_requested.wait()
    return 137


async def ignore_stop(container: FakeContainer) -> int:
    """Never exits on its own and ignores a polite stop: only a kill ends it."""
    container.write("stdout", "stubborn")
    await asyncio.Event().wait()
    return 0


async def run_out_of_memory(container: FakeContainer) -> int:
    container.write("stdout", "allocating")
    container.oom = True
    return 137


class FakeDockerClient(DockerClient):
    def __init__(
        self,
        *,
        behavior: Behavior = run_command,
        images: Sequence[str] = ("python:3.12-alpine", "python:3.12", "node:lts", "ubuntu:latest"),
        pull_delay: float = 0.0,
    ) -> None:
        self.behavior = behavior
        self.images = {ref: ImageInfo(ref, f"sha256:{ref}") for ref in images}
        self.pull_delay = pull_delay
        self.pull_errors: list[Exception] = []
        self.pullable: set[str] = {"python:3.12", "python:3.12-alpine", "node:lts", "ubuntu:latest"}
        self.create_error: Exception | None = None
        self.start_error: Exception | None = None
        self.unavailable = False
        self.stream_failures = 0
        self.stream_fail_after = 1
        self.remove_failures = 0
        self.memory_bytes = 10 * 1024 * 1024
        self.containers: dict[str, FakeContainer] = {}
        self.created: list[ContainerSpec] = []
        self.removed: list[str] = []
        self.calls: list[str] = []
        self.pulls: list[str] = []
        self.volumes: list[ResourceInfo] = []
        self.networks: list[ResourceInfo] = []
        self.ticks = iter(range(1, 10**9))
        self.closed = False

    # -- helpers for tests -----------------------------------------------------------------------

    def running(self) -> list[FakeContainer]:
        return [item for item in self.containers.values() if item.running]

    def add_orphan(self, owner: str, *, age_seconds: float = 3600) -> FakeContainer:
        spec = ContainerSpec(
            name=f"orphan-{uuid.uuid4().hex[:6]}",
            image="python:3.12",
            command=("python",),
            environment={},
            labels={"nexora.managed": "true", "nexora.owner": owner},
            working_dir="/workspace",
            user=None,
            cpu_cores=1.0,
            memory_bytes=64 * 1024 * 1024,
            pids_limit=16,
            read_only=True,
            tmpfs={},
            network_mode="none",
            cap_drop=("ALL",),
            security_opt=(),
        )
        container = FakeContainer(uuid.uuid4().hex * 2, spec, self)
        container.created_at = datetime.now(UTC) - timedelta(seconds=age_seconds)
        container.status = "exited"
        container.exit_code = 0
        self.containers[container.id] = container
        return container

    def _guard(self, name: str) -> None:
        self.calls.append(name)
        if self.unavailable:
            raise DockerUnavailable("the fake daemon is down")

    def _get(self, container_id: str) -> FakeContainer:
        container = self.containers.get(container_id)
        if container is None:
            raise ContainerNotFound(f"no such container {container_id[:12]}")
        return container

    # -- DockerClient ----------------------------------------------------------------------------

    async def ping(self) -> RuntimeInfo:
        if self.unavailable:
            return RuntimeInfo(available=False, detail="the fake daemon is down")
        return RuntimeInfo(available=True, version="fake-1.0", cpus=8, memory_bytes=2**34)

    async def inspect_image(self, reference: str) -> ImageInfo | None:
        self._guard("inspect_image")
        return self.images.get(reference)

    async def pull_image(self, reference: str, *, timeout_seconds: float) -> ImageInfo:
        self._guard("pull_image")
        self.pulls.append(reference)
        if self.pull_delay:
            await asyncio.sleep(self.pull_delay)
        if self.pull_errors:
            raise self.pull_errors.pop(0)
        if reference not in self.pullable:
            raise ImagePullError(f"manifest for {reference} not found", permanent=True)
        info = ImageInfo(reference, f"sha256:{reference}")
        self.images[reference] = info
        return info

    async def create_container(self, spec: ContainerSpec) -> str:
        self._guard("create_container")
        if self.create_error is not None:
            raise self.create_error
        if spec.image not in self.images:
            raise ImageNotFound(f"no such image {spec.image}")
        container = FakeContainer(uuid.uuid4().hex * 2, spec, self)
        self.containers[container.id] = container
        self.created.append(spec)
        return container.id

    async def start_container(self, container_id: str) -> None:
        self._guard("start_container")
        container = self._get(container_id)
        if self.start_error is not None:
            raise self.start_error
        container.status = "running"
        container.started_at = datetime.now(UTC)

        async def execute() -> None:
            try:
                code = await self.behavior(container)
            except asyncio.CancelledError:
                code = 137
            except Exception:
                code = 1
            container.finish(code)

        container.task = asyncio.create_task(execute())

    async def stop_container(self, container_id: str, grace_seconds: float) -> None:
        self._guard("stop_container")
        container = self.containers.get(container_id)
        if container is None or container.done.is_set():
            return
        container.stop_requested.set()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(container.done.wait(), timeout=min(grace_seconds, 0.5))
        if not container.done.is_set():
            await self.kill_container(container_id)

    async def kill_container(self, container_id: str) -> None:
        self._guard("kill_container")
        container = self.containers.get(container_id)
        if container is None or container.done.is_set():
            return
        if container.task is not None:
            container.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await container.task
        container.finish(137)

    async def remove_container(self, container_id: str) -> None:
        self._guard("remove_container")
        if self.remove_failures > 0:
            self.remove_failures -= 1
            raise DockerError("removal in progress")
        container = self.containers.get(container_id)
        if container is None:
            return
        if not container.done.is_set():
            await self.kill_container(container_id)
        del self.containers[container_id]
        self.removed.append(container_id)

    async def inspect_container(self, container_id: str) -> ContainerInfo | None:
        self._guard("inspect_container")
        container = self.containers.get(container_id)
        if container is None:
            return None
        return ContainerInfo(
            container_id=container.id,
            name=container.spec.name,
            image=container.spec.image,
            status=container.status,
            running=container.running,
            exit_code=container.exit_code,
            oom_killed=container.oom,
            started_at=container.started_at,
            finished_at=container.finished_at,
            created_at=container.created_at,
            labels=dict(container.spec.labels),
        )

    async def wait_container(self, container_id: str, timeout_seconds: float) -> int | None:
        self._guard("wait_container")
        container = self._get(container_id)
        try:
            await asyncio.wait_for(container.done.wait(), timeout=timeout_seconds)
        except TimeoutError:
            return None
        return container.exit_code

    async def stream_logs(  # type: ignore[override]
        self, container_id: str, stream: LogStreamName, *, since: float | None = None
    ) -> AsyncIterator[LogFrame]:
        self._guard("stream_logs")
        container = self._get(container_id)
        index = 0
        sent = 0
        while True:
            frames = container.frames
            while index < len(frames):
                name, stamp, data = frames[index]
                index += 1
                if name != stream or (since is not None and stamp.timestamp() < since):
                    continue
                if self.stream_failures > 0 and sent >= self.stream_fail_after:
                    self.stream_failures -= 1
                    raise DockerUnavailable("the log stream broke")
                sent += 1
                yield LogFrame(stamp, data)
            if container.done.is_set() and index >= len(container.frames):
                return
            await asyncio.sleep(0.01)

    async def get_logs(
        self,
        container_id: str,
        *,
        stream: LogStreamName | None = None,
        tail: int | None = None,
        since: float | None = None,
    ) -> list[LogFrame]:
        self._guard("get_logs")
        container = self._get(container_id)
        frames = [
            LogFrame(stamp, data)
            for name, stamp, data in container.frames
            if (stream is None or name == stream) and (since is None or stamp.timestamp() >= since)
        ]
        return frames[-tail:] if tail else frames

    async def stats(self, container_id: str) -> ContainerStats | None:
        self._guard("stats")
        container = self.containers.get(container_id)
        if container is None:
            return None
        return ContainerStats(
            cpu_percent=5.0,
            memory_bytes=self.memory_bytes,
            memory_limit_bytes=container.spec.memory_bytes,
            pids=3,
        )

    async def list_containers(self, labels: Sequence[str]) -> list[ContainerInfo]:
        self._guard("list_containers")
        wanted = dict(item.split("=", 1) for item in labels)
        found = [
            await self.inspect_container(container.id)
            for container in self.containers.values()
            if all(container.spec.labels.get(key) == value for key, value in wanted.items())
        ]
        return [item for item in found if item is not None]

    async def list_volumes(self, labels: Sequence[str]) -> list[ResourceInfo]:
        self._guard("list_volumes")
        return self._filter(self.volumes, labels)

    async def remove_volume(self, volume_id: str) -> None:
        self._guard("remove_volume")
        self.volumes = [item for item in self.volumes if item.resource_id != volume_id]

    async def list_networks(self, labels: Sequence[str]) -> list[ResourceInfo]:
        self._guard("list_networks")
        return self._filter(self.networks, labels)

    async def remove_network(self, network_id: str) -> None:
        self._guard("remove_network")
        self.networks = [item for item in self.networks if item.resource_id != network_id]

    @staticmethod
    def _filter(items: list[ResourceInfo], labels: Sequence[str]) -> list[ResourceInfo]:
        wanted = dict(item.split("=", 1) for item in labels)
        return [
            item
            for item in items
            if all(item.labels.get(key) == value for key, value in wanted.items())
        ]

    async def close(self) -> None:
        self.closed = True
