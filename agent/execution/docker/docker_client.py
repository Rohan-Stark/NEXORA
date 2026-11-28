"""The only module that talks to the Docker SDK (everything else uses `DockerClient`)."""

import asyncio
import contextlib
import functools
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, Literal

import docker
from docker.errors import APIError, DockerException, NotFound
from docker.errors import ImageNotFound as SdkImageNotFound
from docker.types import DeviceRequest, LogConfig, Ulimit
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import ReadTimeout

from nexora_agent.execution.docker.errors import (
    ContainerCreateError,
    ContainerNotFound,
    ContainerStartError,
    DockerError,
    DockerTimeout,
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
from nexora_agent.execution.monitoring.container_metrics import ContainerStats, parse_stats

DEFAULT_TIMEOUT_SECONDS = 60
_PERMANENT_PULL_MARKERS = (
    "not found",
    "manifest unknown",
    "repository does not exist",
    "denied",
    "unauthorized",
    "authentication required",
    "invalid reference",
    "no such image",
)
LogStreamName = Literal["stdout", "stderr"]


class DockerClient(ABC):
    """Everything the execution plane needs from a container runtime."""

    @abstractmethod
    async def ping(self) -> RuntimeInfo: ...

    @abstractmethod
    async def inspect_image(self, reference: str) -> ImageInfo | None: ...

    @abstractmethod
    async def pull_image(self, reference: str, *, timeout_seconds: float) -> ImageInfo: ...

    @abstractmethod
    async def create_container(self, spec: ContainerSpec) -> str: ...

    @abstractmethod
    async def start_container(self, container_id: str) -> None: ...

    @abstractmethod
    async def stop_container(self, container_id: str, grace_seconds: float) -> None: ...

    @abstractmethod
    async def kill_container(self, container_id: str) -> None: ...

    @abstractmethod
    async def remove_container(self, container_id: str) -> None: ...

    @abstractmethod
    async def inspect_container(self, container_id: str) -> ContainerInfo | None: ...

    @abstractmethod
    async def wait_container(self, container_id: str, timeout_seconds: float) -> int | None:
        """The exit code once the container has stopped, or None if it is still running."""

    @abstractmethod
    def stream_logs(
        self, container_id: str, stream: LogStreamName, *, since: float | None = None
    ) -> AsyncIterator[LogFrame]:
        """Follow one output stream until the container's output ends."""

    @abstractmethod
    async def get_logs(
        self,
        container_id: str,
        *,
        stream: LogStreamName | None = None,
        tail: int | None = None,
        since: float | None = None,
    ) -> list[LogFrame]:
        """Logs already written (one stream, or both when `stream` is None), for catch-up."""

    @abstractmethod
    async def stats(self, container_id: str) -> ContainerStats | None: ...

    @abstractmethod
    async def list_containers(self, labels: Sequence[str]) -> list[ContainerInfo]: ...

    @abstractmethod
    async def list_volumes(self, labels: Sequence[str]) -> list[ResourceInfo]: ...

    @abstractmethod
    async def remove_volume(self, volume_id: str) -> None: ...

    @abstractmethod
    async def list_networks(self, labels: Sequence[str]) -> list[ResourceInfo]: ...

    @abstractmethod
    async def remove_network(self, network_id: str) -> None: ...

    async def close(self) -> None:
        return None


def parse_reference(reference: str) -> tuple[str, str]:
    """Split `registry/name:tag` into repository and tag (`latest` when absent); a digest stays whole."""
    if "@" in reference:
        return reference, ""
    head, _, tail = reference.rpartition(":")
    if head and "/" not in tail:
        return head, tail
    return reference, "latest"


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or value.startswith("0001-"):
        return None
    text = value.rstrip("Z")
    if "." in text:
        base, _, fraction = text.partition(".")
        text = f"{base}.{fraction[:6]}"
    try:
        return datetime.fromisoformat(text).replace(tzinfo=UTC)
    except ValueError:
        return None


def _container_info(attrs: Mapping[str, Any]) -> ContainerInfo:
    state = attrs.get("State") or {}
    config = attrs.get("Config") or {}
    status = str(state.get("Status") or "unknown")
    running = bool(state.get("Running"))
    exit_code = state.get("ExitCode")
    return ContainerInfo(
        container_id=str(attrs.get("Id", "")),
        name=str(attrs.get("Name", "")).lstrip("/"),
        image=str(config.get("Image") or attrs.get("Image") or ""),
        status=status,
        running=running,
        exit_code=None if running or not isinstance(exit_code, int) else exit_code,
        oom_killed=bool(state.get("OOMKilled")),
        error=str(state.get("Error") or ""),
        started_at=_parse_time(state.get("StartedAt")),
        finished_at=_parse_time(state.get("FinishedAt")),
        created_at=_parse_time(attrs.get("Created")),
        labels=dict(config.get("Labels") or {}),
    )


def _parse_frame(chunk: bytes) -> LogFrame:
    """A timestamped frame is `<RFC3339Nano> <payload>`; anything else is passed through."""
    head, space, rest = chunk.partition(b" ")
    if space and len(head) >= 20 and head[:1].isdigit():
        stamp = _parse_time(head.decode("ascii", errors="ignore"))
        if stamp is not None:
            return LogFrame(stamp, rest)
    return LogFrame(None, chunk)


def default_sdk_client(timeout: float = 3) -> Any:
    """A Docker SDK client from the environment (`DOCKER_HOST` and friends); for reachability probes."""
    return docker.from_env(timeout=int(timeout))


class SdkDockerClient(DockerClient):
    """`DockerClient` on the Docker SDK. Blocking SDK calls run on a dedicated thread pool."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_threads: int = 64,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._base_url = base_url
        self._timeout = timeout_seconds
        self._factory = client_factory
        self._client: Any = None
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=max_threads, thread_name_prefix="docker-sdk")

    # -- plumbing ------------------------------------------------------------------------------

    def _sdk(self) -> Any:
        with self._lock:
            if self._client is None:
                if self._factory is not None:
                    self._client = self._factory()
                elif self._base_url:
                    self._client = docker.DockerClient(
                        base_url=self._base_url, timeout=int(self._timeout)
                    )
                else:
                    self._client = docker.from_env(timeout=int(self._timeout))
            return self._client

    async def _run[T](
        self,
        function: Callable[..., T],
        *args: Any,
        missing: type[DockerError] | None = None,
        **kwargs: Any,
    ) -> T:
        loop = asyncio.get_running_loop()
        call = functools.partial(self._translated, function, missing, *args, **kwargs)
        return await loop.run_in_executor(self._pool, call)

    def _translated[T](
        self,
        function: Callable[..., T],
        missing: type[DockerError] | None,
        *args: Any,
        **kwargs: Any,
    ) -> T:
        try:
            return function(*args, **kwargs)
        except DockerError:
            raise
        except (SdkImageNotFound, NotFound) as error:
            raise (missing or DockerError)(self._message(error)) from error
        except APIError as error:
            raise DockerError(self._message(error), status=error.status_code) from error
        except ReadTimeout as error:
            raise DockerTimeout("the Docker daemon did not answer in time") from error
        except (RequestsConnectionError, PermissionError, DockerException, OSError) as error:
            raise DockerUnavailable(f"the Docker daemon is unreachable: {error}") from error

    @staticmethod
    def _message(error: Exception) -> str:
        explanation = getattr(error, "explanation", None)
        return str(explanation or error)

    # -- runtime -------------------------------------------------------------------------------

    async def ping(self) -> RuntimeInfo:
        def probe() -> RuntimeInfo:
            sdk = self._sdk()
            sdk.ping()
            info = sdk.info()
            return RuntimeInfo(
                available=True,
                version=str(sdk.version().get("Version") or "") or None,
                cpus=info.get("NCPU"),
                memory_bytes=info.get("MemTotal"),
            )

        try:
            return await self._run(probe)
        except DockerError as error:
            return RuntimeInfo(available=False, detail=error.message)

    # -- images --------------------------------------------------------------------------------

    @staticmethod
    def _image_info(reference: str, image: Any) -> ImageInfo:
        attrs = image.attrs or {}
        return ImageInfo(
            reference=reference,
            image_id=str(attrs.get("Id") or image.id or ""),
            digests=tuple(attrs.get("RepoDigests") or ()),
            size_bytes=attrs.get("Size"),
        )

    async def inspect_image(self, reference: str) -> ImageInfo | None:
        def inspect() -> ImageInfo | None:
            try:
                return self._image_info(reference, self._sdk().images.get(reference))
            except SdkImageNotFound:
                return None

        return await self._run(inspect)

    async def pull_image(self, reference: str, *, timeout_seconds: float) -> ImageInfo:
        def pull() -> ImageInfo:
            sdk = self._sdk()
            repository, tag = parse_reference(reference)
            deadline = time.monotonic() + timeout_seconds
            try:
                stream = sdk.api.pull(repository, tag=tag or None, stream=True, decode=True)
                for chunk in stream:
                    if time.monotonic() > deadline:
                        close = getattr(stream, "close", None)
                        if close is not None:
                            close()
                        raise DockerTimeout(
                            f"pulling {reference} took longer than {timeout_seconds:g}s"
                        )
                    error = chunk.get("error") if isinstance(chunk, dict) else None
                    if error:
                        raise ImagePullError(
                            str(error), permanent=_is_permanent_pull_error(str(error))
                        )
                return self._image_info(reference, sdk.images.get(reference))
            except (SdkImageNotFound, NotFound) as error:
                raise ImagePullError(self._message(error), permanent=True) from error
            except APIError as error:
                text = self._message(error)
                raise ImagePullError(
                    text,
                    permanent=_is_permanent_pull_error(text)
                    or error.status_code in (401, 403, 404),
                ) from error

        return await self._run(pull)

    # -- containers ----------------------------------------------------------------------------

    async def create_container(self, spec: ContainerSpec) -> str:
        def create() -> str:
            options: dict[str, Any] = {
                "image": spec.image,
                "command": list(spec.command) if spec.command else None,
                "name": spec.name,
                "environment": dict(spec.environment),
                "labels": dict(spec.labels),
                "working_dir": spec.working_dir,
                "user": spec.user,
                "nano_cpus": int(spec.cpu_cores * 1_000_000_000),
                "mem_limit": spec.memory_bytes,
                "memswap_limit": spec.memory_bytes,
                "pids_limit": spec.pids_limit,
                "read_only": spec.read_only,
                "tmpfs": dict(spec.tmpfs),
                "network_mode": spec.network_mode,
                "cap_drop": list(spec.cap_drop),
                "security_opt": list(spec.security_opt),
                "privileged": False,
                "init": spec.init,
                "detach": True,
                "tty": False,
                "stdin_open": False,
                "stop_timeout": spec.stop_timeout_seconds,
                "ulimits": [Ulimit(name="nofile", soft=spec.nofile_limit, hard=spec.nofile_limit)],
                "log_config": LogConfig(
                    type=LogConfig.types.JSON,
                    config={"max-size": spec.log_max_size, "max-file": str(spec.log_max_files)},
                ),
            }
            if spec.gpu:
                options["device_requests"] = [DeviceRequest(count=1, capabilities=[["gpu"]])]
            try:
                return str(self._sdk().containers.create(**options).id)
            except SdkImageNotFound as error:
                raise ImageNotFound(self._message(error)) from error
            except APIError as error:
                raise ContainerCreateError(
                    self._message(error), status=error.status_code
                ) from error

        return await self._run(create)

    async def start_container(self, container_id: str) -> None:
        def start() -> None:
            try:
                self._sdk().containers.get(container_id).start()
            except NotFound as error:
                raise ContainerNotFound(self._message(error)) from error
            except APIError as error:
                raise ContainerStartError(self._message(error), status=error.status_code) from error

        await self._run(start)

    async def stop_container(self, container_id: str, grace_seconds: float) -> None:
        def stop() -> None:
            try:
                self._sdk().containers.get(container_id).stop(timeout=max(0, int(grace_seconds)))
            except NotFound:
                return
            except APIError as error:
                # 304: already stopped.
                if error.status_code != 304:
                    raise

        await self._run(stop)

    async def kill_container(self, container_id: str) -> None:
        def kill() -> None:
            try:
                self._sdk().containers.get(container_id).kill()
            except NotFound:
                return
            except APIError as error:
                # 409: not running.
                if error.status_code != 409:
                    raise

        await self._run(kill)

    async def remove_container(self, container_id: str) -> None:
        def remove() -> None:
            try:
                self._sdk().containers.get(container_id).remove(force=True, v=True)
            except NotFound:
                return

        await self._run(remove)

    async def inspect_container(self, container_id: str) -> ContainerInfo | None:
        def inspect() -> ContainerInfo | None:
            try:
                container = self._sdk().containers.get(container_id)
            except NotFound:
                return None
            return _container_info(container.attrs)

        return await self._run(inspect)

    async def wait_container(self, container_id: str, timeout_seconds: float) -> int | None:
        def wait() -> int | None:
            try:
                container = self._sdk().containers.get(container_id)
            except NotFound as error:
                raise ContainerNotFound(self._message(error)) from error
            try:
                answer = container.wait(timeout=max(0.1, timeout_seconds))
            except (ReadTimeout, RequestsConnectionError):
                return None  # still running; a real outage shows on the next call
            code = (answer or {}).get("StatusCode")
            return int(code) if code is not None else None

        return await self._run(wait)

    async def stream_logs(
        self, container_id: str, stream: LogStreamName, *, since: float | None = None
    ) -> AsyncIterator[LogFrame]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[LogFrame | BaseException | None] = asyncio.Queue(maxsize=256)
        stop = threading.Event()
        handle: dict[str, Any] = {}

        def put(item: LogFrame | BaseException | None) -> None:
            if stop.is_set():
                return
            asyncio.run_coroutine_threadsafe(queue.put(item), loop).result()

        def pump() -> None:
            try:
                container = self._sdk().containers.get(container_id)
                options: dict[str, Any] = {
                    "stream": True,
                    "follow": True,
                    "stdout": stream == "stdout",
                    "stderr": stream == "stderr",
                    "timestamps": True,
                }
                if since is not None:
                    options["since"] = since
                source = container.logs(**options)
                handle["source"] = source
                for chunk in source:
                    if stop.is_set():
                        break
                    put(_parse_frame(chunk))
                put(None)
            except NotFound:
                put(None)
            except BaseException as error:  # delivered to the consumer, never lost in the thread
                if not stop.is_set():
                    with contextlib.suppress(Exception):
                        put(self._wrap_stream_error(error))

        future = loop.run_in_executor(self._pool, pump)
        try:
            while True:
                item = await queue.get()
                if item is None:
                    return
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            stop.set()
            source = handle.get("source")
            close = getattr(source, "close", None)
            if close is not None:
                with contextlib.suppress(Exception):
                    close()
            while not queue.empty():
                queue.get_nowait()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(future), timeout=2)

    @staticmethod
    def _wrap_stream_error(error: BaseException) -> BaseException:
        if isinstance(error, DockerError):
            return error
        if isinstance(error, ReadTimeout):
            return DockerTimeout("the log stream went quiet")
        return DockerUnavailable(f"the log stream broke: {error}")

    async def get_logs(
        self,
        container_id: str,
        *,
        stream: LogStreamName | None = None,
        tail: int | None = None,
        since: float | None = None,
    ) -> list[LogFrame]:
        def read() -> list[LogFrame]:
            try:
                container = self._sdk().containers.get(container_id)
            except NotFound as error:
                raise ContainerNotFound(self._message(error)) from error
            options: dict[str, Any] = {
                "stream": True,
                "follow": False,
                "timestamps": True,
                "stdout": stream in (None, "stdout"),
                "stderr": stream in (None, "stderr"),
            }
            if tail is not None:
                options["tail"] = tail
            if since is not None:
                options["since"] = since
            return [_parse_frame(chunk) for chunk in container.logs(**options)]

        return await self._run(read)

    async def stats(self, container_id: str) -> ContainerStats | None:
        def sample() -> ContainerStats | None:
            try:
                raw = self._sdk().containers.get(container_id).stats(stream=False)
            except NotFound:
                return None
            return parse_stats(raw)

        return await self._run(sample)

    async def list_containers(self, labels: Sequence[str]) -> list[ContainerInfo]:
        def listing() -> list[ContainerInfo]:
            found = self._sdk().containers.list(all=True, filters={"label": list(labels)})
            return [_container_info(item.attrs) for item in found]

        return await self._run(listing)

    async def list_volumes(self, labels: Sequence[str]) -> list[ResourceInfo]:
        def listing() -> list[ResourceInfo]:
            found = self._sdk().volumes.list(filters={"label": list(labels)})
            return [
                ResourceInfo(str(item.id), str(item.name), dict(item.attrs.get("Labels") or {}))
                for item in found
            ]

        return await self._run(listing)

    async def remove_volume(self, volume_id: str) -> None:
        def remove() -> None:
            with contextlib.suppress(NotFound):
                self._sdk().volumes.get(volume_id).remove(force=True)

        await self._run(remove)

    async def list_networks(self, labels: Sequence[str]) -> list[ResourceInfo]:
        def listing() -> list[ResourceInfo]:
            found = self._sdk().networks.list(filters={"label": list(labels)})
            return [
                ResourceInfo(str(item.id), str(item.name), dict(item.attrs.get("Labels") or {}))
                for item in found
            ]

        return await self._run(listing)

    async def remove_network(self, network_id: str) -> None:
        def remove() -> None:
            with contextlib.suppress(NotFound):
                self._sdk().networks.get(network_id).remove()

        await self._run(remove)

    async def close(self) -> None:
        with self._lock:
            client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()
        self._pool.shutdown(wait=False, cancel_futures=True)


def _is_permanent_pull_error(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _PERMANENT_PULL_MARKERS)
