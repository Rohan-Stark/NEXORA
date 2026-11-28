"""Live capture of a container's output: follow both streams, keep a tail, forward every line."""

import asyncio
import contextlib
from collections.abc import Iterable

from nexora_agent.app.retry import Sleep
from nexora_agent.execution.context import OutputSink
from nexora_agent.execution.docker.docker_client import DockerClient, LogStreamName
from nexora_agent.execution.docker.errors import DockerError
from nexora_agent.execution.docker.models import LogFrame
from nexora_agent.execution.execution_event import EventKind, ExecutionEventLog
from nexora_agent.execution.output import LineAssembler, TailBuffer, split_line
from nexora_agent.logging.logger import get_logger
from nexora_agent.logging.records import LogLevel, LogStream

_log = get_logger(__name__)
_STREAMS: dict[LogStreamName, LogStream] = {"stdout": LogStream.STDOUT, "stderr": LogStream.STDERR}


class _StreamState:
    """One stream's position, so a reconnect continues instead of repeating or skipping lines.

    The runtime stamps every frame. After a break the stream is reopened `since` the last stamp seen;
    frames older than it are skipped, and so are as many frames at exactly that stamp as were already
    forwarded.
    """

    def __init__(self) -> None:
        self.assembler = LineAssembler()
        self.last: float | None = None
        self._seen_at_last = 0
        self._skip = 0

    @property
    def since(self) -> float | None:
        return self.last

    def resume(self) -> None:
        self._skip = self._seen_at_last if self.last is not None else 0

    def accept(self, frame: LogFrame) -> list[str]:
        stamp = frame.timestamp.timestamp() if frame.timestamp else None
        if stamp is not None and self.last is not None:
            if stamp < self.last:
                return []
            if stamp == self.last and self._skip > 0:
                self._skip -= 1
                return []
        if stamp is not None:
            if stamp == self.last:
                self._seen_at_last += 1
            else:
                self.last = stamp
                self._seen_at_last = 1
        return self.assembler.feed(frame.data)

    def finish(self) -> list[str]:
        return self.assembler.feed(b"", final=True)


class LogCapture:
    """Follows stdout and stderr of one container until the container's output ends."""

    def __init__(
        self,
        client: DockerClient,
        container_id: str,
        *,
        sink: OutputSink | None,
        events: ExecutionEventLog | None = None,
        capture_bytes: int = 65_536,
        max_reconnects: int = 5,
        reconnect_delay: float = 0.25,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._client = client
        self._container_id = container_id
        self._sink = sink
        self._events = events
        self._max_reconnects = max_reconnects
        self._reconnect_delay = reconnect_delay
        self._sleep = sleep
        self._tails = {"stdout": TailBuffer(capture_bytes), "stderr": TailBuffer(capture_bytes)}
        self._states: dict[LogStreamName, _StreamState] = {
            "stdout": _StreamState(),
            "stderr": _StreamState(),
        }
        self._task: asyncio.Task[None] | None = None
        self.output_bytes = 0
        self.lines = 0
        self.reconnects = 0
        self.incomplete: set[LogStreamName] = set()

    @property
    def stdout(self) -> str:
        return self._tails["stdout"].text

    @property
    def stderr(self) -> str:
        return self._tails["stderr"].text

    @property
    def stdout_truncated(self) -> bool:
        return self._tails["stdout"].truncated

    @property
    def stderr_truncated(self) -> bool:
        return self._tails["stderr"].truncated

    @property
    def complete(self) -> bool:
        """True when both streams were followed to their end without giving up."""
        return not self.incomplete

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(
                self._run(), name=f"log-capture-{self._container_id[:12]}"
            )

    async def drain(self, timeout_seconds: float) -> bool:
        """Wait for the streams to reach their end; give up on a stream that does not."""
        task = self._task
        if task is None:
            return True
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout_seconds)
        except TimeoutError:
            await self.cancel()
            self.incomplete.update(("stdout", "stderr"))
            return False
        return self.complete

    async def cancel(self) -> None:
        task = self._task
        if task is None:
            return
        if not task.done():
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    async def recover(self) -> int:
        """Fetch what an interrupted stream missed from the runtime's stored logs; returns lines added."""
        before = self.lines
        for name in sorted(self.incomplete):
            state = self._states[name]
            state.resume()
            try:
                frames = await self._client.get_logs(
                    self._container_id, stream=name, since=state.since
                )
            except DockerError as error:
                self._warn(f"could not recover {name}: {error.message}")
                continue
            self._forward(name, (line for frame in frames for line in state.accept(frame)))
            self._forward(name, state.finish())
            self.incomplete.discard(name)
        return self.lines - before

    async def _run(self) -> None:
        await asyncio.gather(self._follow("stdout"), self._follow("stderr"))

    async def _follow(self, name: LogStreamName) -> None:
        state = self._states[name]
        failures = 0
        while True:
            state.resume()
            try:
                async for frame in self._client.stream_logs(
                    self._container_id, name, since=state.since
                ):
                    self._forward(name, state.accept(frame))
                break
            except DockerError as error:
                failures += 1
                self.reconnects += 1
                if failures > self._max_reconnects:
                    self.incomplete.add(name)
                    self._warn(f"{name} stream lost after {failures} attempts: {error.message}")
                    return
                _log.warning(
                    "logs.stream_broken", stream=name, error=error.message, attempt=failures
                )
                await self._sleep(self._reconnect_delay * failures)
        self._forward(name, state.finish())

    def _forward(self, name: LogStreamName, lines: Iterable[str]) -> None:
        for line in lines:
            for piece in split_line(line):
                self._tails[name].append(piece + "\n")
                self.output_bytes += len(piece.encode()) + 1
                self.lines += 1
                if self._sink is None:
                    continue
                try:
                    self._sink.write(_STREAMS[name], piece)
                except Exception:
                    _log.exception("logs.sink_failed")

    def _warn(self, message: str) -> None:
        if self._events is not None:
            self._events.emit(EventKind.LOGS, message, LogLevel.WARNING)
