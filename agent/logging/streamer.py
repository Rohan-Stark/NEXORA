import asyncio
import contextlib
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryPolicy
from nexora_agent.communication.models import LogBatchRequest, LogBatchResult, LogEntryWire
from nexora_agent.exceptions import ApiError, AuthenticationRejected, CoordinatorUnavailable
from nexora_agent.logging.logger import get_logger
from nexora_agent.logging.records import LogLevel, LogStream
from nexora_agent.state.local_store import LocalStore, PendingLogBatch

_log = get_logger(__name__)

# Approximate JSON framing per entry (keys, level, stream, timestamp), counted against batch bytes.
_ENTRY_OVERHEAD_BYTES = 160


class LogSender(Protocol):
    async def send_logs(self, task_id: UUID, batch: LogBatchRequest) -> LogBatchResult: ...


@dataclass(frozen=True, slots=True)
class LogLimits:
    """Per-request limits; the coordinator advertises its own at registration."""

    max_entries: int = 500
    max_batch_bytes: int = 1_048_576
    max_message_bytes: int = 8_192


@dataclass(slots=True, eq=False)
class _Batch:
    entries: list[LogEntryWire]
    failures: int = 0


@dataclass(slots=True)
class _Channel:
    task_id: UUID
    attempt: int
    next_seq: int = 0
    buffer: list[LogEntryWire] = field(default_factory=list)
    queue: deque[_Batch] = field(default_factory=deque)
    retry_at: float = 0.0
    failures: int = 0
    closed: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def pending(self) -> int:
        return len(self.buffer) + sum(len(batch.entries) for batch in self.queue)


def split_message(message: str, limit: int) -> Iterator[str]:
    """Cut a message into chunks of at most `limit` UTF-8 bytes without splitting a character."""
    encoded = message.encode()
    limit = max(limit, 4)
    if len(encoded) <= limit:
        yield message
        return
    start = 0
    while start < len(encoded):
        end = min(start + limit, len(encoded))
        while end < len(encoded) and (encoded[end] & 0xC0) == 0x80:
            end -= 1
        yield encoded[start:end].decode()
        start = end


class TaskLogSink:
    """Adapts a task's output to the streamer; stdout is INFO, stderr is WARNING."""

    def __init__(self, streamer: "LogStreamer", task_id: UUID, attempt: int) -> None:
        self._streamer = streamer
        self._task_id = task_id
        self._attempt = attempt

    def write(self, stream: LogStream, text: str) -> None:
        level = LogLevel.WARNING if stream is LogStream.STDERR else LogLevel.INFO
        self._streamer.emit(self._task_id, self._attempt, level, stream, text)

    def system(self, level: LogLevel, text: str) -> None:
        self._streamer.emit(self._task_id, self._attempt, level, LogStream.SYSTEM, text)


class LogStreamer:
    """Buffers task output, delivers it in batches and keeps what it cannot deliver.

    Batches that fail stay in a per-task retry queue (persisted to the local store) and are resent with
    backoff. Delivery is idempotent on the coordinator (`attempt`, `seq`), so resending is safe.
    """

    def __init__(
        self,
        sender: LogSender,
        store: LocalStore,
        metrics: RuntimeMetrics,
        policy: RetryPolicy,
        *,
        limits: LogLimits | None = None,
        flush_interval: float = 1.0,
        max_pending_entries: int = 50_000,
    ) -> None:
        self._sender = sender
        self._store = store
        self._metrics = metrics
        self._policy = policy
        self.limits = limits or LogLimits()
        self._flush_interval = flush_interval
        self._max_pending = max_pending_entries
        self._on_auth_lost: Callable[[], None] | None = None
        self._channels: dict[tuple[UUID, int], _Channel] = {}
        self._wake = asyncio.Event()
        self._stopping = False
        self._task: asyncio.Task[None] | None = None
        self._persisted_entries = 0
        self._overflow_warned = False

    @property
    def pending_count(self) -> int:
        return sum(channel.pending for channel in self._channels.values())

    def bind_auth_lost(self, callback: Callable[[], None]) -> None:
        self._on_auth_lost = callback

    def sink_for(self, task_id: UUID, attempt: int) -> TaskLogSink:
        return TaskLogSink(self, task_id, attempt)

    def emit(
        self,
        task_id: UUID,
        attempt: int,
        level: LogLevel,
        stream: LogStream,
        message: str,
        timestamp: datetime | None = None,
    ) -> None:
        channel = self._channels.setdefault((task_id, attempt), _Channel(task_id, attempt))
        stamp = timestamp or datetime.now(UTC)
        for chunk in split_message(message, self.limits.max_message_bytes):
            channel.buffer.append(
                LogEntryWire(
                    seq=channel.next_seq, level=level, stream=stream, message=chunk, timestamp=stamp
                )
            )
            channel.next_seq += 1
        self._enforce_capacity()
        if len(channel.buffer) >= self.limits.max_entries:
            self._wake.set()

    def close_task(self, task_id: UUID, attempt: int) -> None:
        """No more output is expected; the channel is dropped once everything is delivered."""
        channel = self._channels.get((task_id, attempt))
        if channel is not None:
            channel.closed = True
            self._wake.set()

    def restore(self) -> int:
        """Reload batches a previous run could not deliver."""
        restored = 0
        for saved in self._store.state.pending_logs:
            entries = [LogEntryWire.model_validate(item) for item in saved.entries]
            if not entries:
                continue
            channel = self._channels.setdefault(
                (saved.task_id, saved.attempt),
                _Channel(saved.task_id, saved.attempt, closed=True),
            )
            channel.queue.append(_Batch(entries, failures=1))
            channel.next_seq = max(channel.next_seq, max(entry.seq for entry in entries) + 1)
            restored += len(entries)
        self._store.state.pending_logs = []
        self._persisted_entries = 0
        return restored

    def start(self) -> None:
        if self._task is None:
            self._stopping = False
            self._task = asyncio.create_task(self._loop(), name="log-streamer")

    async def _loop(self) -> None:
        while not self._stopping:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self._flush_interval)
            self._wake.clear()
            await self._round()

    async def _round(self) -> None:
        for key, channel in list(self._channels.items()):
            drained = await self._deliver(channel, force=False)
            if drained and channel.closed:
                del self._channels[key]
        self._persist()

    async def flush(
        self, task_id: UUID | None = None, timeout_seconds: float | None = None
    ) -> bool:
        """Try to deliver everything buffered (for one task or all); returns whether nothing is left."""
        channels = [
            channel
            for channel in list(self._channels.values())
            if task_id is None or channel.task_id == task_id
        ]

        async def attempt() -> bool:
            drained = [await self._deliver(channel, force=True) for channel in channels]
            return all(drained)

        try:
            return await asyncio.wait_for(attempt(), timeout=timeout_seconds)
        except TimeoutError:
            return False

    async def stop(self, timeout_seconds: float) -> None:
        """Stop the loop, make a final delivery attempt, then persist whatever is left."""
        self._stopping = True
        self._wake.set()
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self.flush(timeout_seconds=timeout_seconds)
        self._persist(include_buffer=True)

    async def _deliver(self, channel: _Channel, *, force: bool) -> bool:
        # The loop and a task-end flush can both deliver one channel; the lock keeps batches in order.
        async with channel.lock:
            self._cut(channel)
            while channel.queue:
                if not force and time.monotonic() < channel.retry_at:
                    return False
                batch = channel.queue[0]
                try:
                    result = await self._sender.send_logs(
                        channel.task_id,
                        LogBatchRequest(attempt=channel.attempt, entries=batch.entries),
                    )
                except AuthenticationRejected:
                    self._note_failure(channel, batch, "authentication_rejected")
                    if self._on_auth_lost is not None:
                        self._on_auth_lost()
                    return False
                except CoordinatorUnavailable as error:
                    self._note_failure(channel, batch, error.code)
                    return False
                except ApiError as error:
                    if error.status_code == 413 and len(batch.entries) > 1:
                        middle = len(batch.entries) // 2
                        self._discard(channel, batch)
                        channel.queue.extendleft(
                            [_Batch(batch.entries[middle:]), _Batch(batch.entries[:middle])]
                        )
                        continue
                    self._discard(channel, batch)
                    self._metrics.increment("logs_dropped_count", len(batch.entries))
                    _log.warning(
                        "logs.batch_dropped",
                        task_id=str(channel.task_id),
                        attempt=channel.attempt,
                        entries=len(batch.entries),
                        status=error.status_code,
                        error_code=error.error_code,
                    )
                    continue
                self._discard(channel, batch)
                channel.failures = 0
                self._metrics.increment("logs_sent_count", result.accepted + result.duplicates)
                if result.dropped:
                    self._metrics.increment("logs_dropped_count", result.dropped)
            return True

    @staticmethod
    def _discard(channel: _Channel, batch: _Batch) -> None:
        """Remove a batch by identity; capacity enforcement may already have dropped it."""
        with contextlib.suppress(ValueError):
            channel.queue.remove(batch)

    def _note_failure(self, channel: _Channel, batch: _Batch, reason: str) -> None:
        batch.failures += 1
        channel.failures += 1
        channel.retry_at = time.monotonic() + self._policy.delay(channel.failures)
        self._metrics.increment("retry_count")
        self._metrics.increment("log_delivery_failures")
        _log.warning(
            "logs.delivery_failed",
            task_id=str(channel.task_id),
            reason=reason,
            queued_entries=channel.pending,
            consecutive_failures=channel.failures,
        )

    def _cut(self, channel: _Channel) -> None:
        limits = self.limits
        while channel.buffer:
            count = 0
            size = 0
            for entry in channel.buffer:
                entry_size = len(entry.message.encode()) + _ENTRY_OVERHEAD_BYTES
                if count and (
                    count >= limits.max_entries or size + entry_size > limits.max_batch_bytes
                ):
                    break
                count += 1
                size += entry_size
            channel.queue.append(_Batch(channel.buffer[:count]))
            del channel.buffer[:count]

    def _enforce_capacity(self) -> None:
        while self.pending_count > self._max_pending:
            channel = max(self._channels.values(), key=lambda item: item.pending)
            if channel.queue:
                dropped = len(channel.queue.popleft().entries)
            else:
                dropped = 1
                del channel.buffer[0]
            self._metrics.increment("logs_dropped_count", dropped)
            if not self._overflow_warned:
                self._overflow_warned = True
                _log.error("logs.buffer_overflow", limit=self._max_pending)

    def _persist(self, *, include_buffer: bool = False) -> None:
        batches: list[PendingLogBatch] = []
        for channel in self._channels.values():
            for batch in channel.queue:
                if batch.failures or include_buffer:
                    batches.append(self._saved(channel, batch.entries))
            if include_buffer and channel.buffer:
                batches.append(self._saved(channel, channel.buffer))
        total = sum(len(item.entries) for item in batches)
        if total == self._persisted_entries and not include_buffer:
            return
        self._store.state.pending_logs = batches
        self._persisted_entries = total
        self._store.save()

    @staticmethod
    def _saved(channel: _Channel, entries: list[LogEntryWire]) -> PendingLogBatch:
        return PendingLogBatch(
            task_id=channel.task_id,
            attempt=channel.attempt,
            entries=[entry.model_dump(mode="json") for entry in entries],
            created_at=datetime.now(UTC),
        )
