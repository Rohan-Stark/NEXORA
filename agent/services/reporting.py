import asyncio
import contextlib
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryEvent, RetryPolicy, Sleep, retry_async
from nexora_agent.communication.api_client import ApiClient
from nexora_agent.communication.models import ResultRequest, StartedRequest
from nexora_agent.exceptions import ApiError, AuthenticationRejected, CoordinatorUnavailable
from nexora_agent.logging.logger import get_logger
from nexora_agent.state.local_store import LocalStore, PendingDelivery

_log = get_logger(__name__)


class TaskReporter:
    """Delivers `started` and `result` reports in order, surviving coordinator outages and restarts."""

    def __init__(
        self,
        api: ApiClient,
        store: LocalStore,
        metrics: RuntimeMetrics,
        policy: RetryPolicy,
        *,
        max_entries: int = 1_000,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._api = api
        self._store = store
        self._metrics = metrics
        self._policy = policy
        self._max_entries = max_entries
        self._on_settled: Callable[[UUID, int], None] | None = None
        self._on_auth_lost: Callable[[], None] | None = None
        self._sleep = sleep
        self._queue: deque[PendingDelivery] = deque()
        self._wake = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._failures = 0
        self._persisted = False

    @property
    def pending_count(self) -> int:
        return len(self._queue)

    def bind(
        self,
        *,
        on_settled: Callable[[UUID, int], None],
        on_auth_lost: Callable[[], None],
    ) -> None:
        """Connect the runtime: `on_settled` fires when a result leaves the queue for good."""
        self._on_settled = on_settled
        self._on_auth_lost = on_auth_lost

    def has_pending(self, task_id: UUID, attempt: int) -> bool:
        return any(item.task_id == task_id and item.attempt == attempt for item in self._queue)

    def discard(self, task_id: UUID, attempt: int) -> int:
        """Forget queued reports for an attempt the coordinator no longer wants."""
        kept = [
            item
            for item in self._queue
            if not (item.task_id == task_id and item.attempt == attempt)
        ]
        removed = len(self._queue) - len(kept)
        if removed:
            self._queue = deque(kept)
            self._persist()
        return removed

    def restore(self) -> int:
        """Reload reports a previous run did not get acknowledged."""
        saved = self._store.state.pending_deliveries
        self._queue.extend(saved)
        self._persisted = bool(saved)
        return len(saved)

    def report_started(self, task_id: UUID, attempt: int, handle: str) -> None:
        payload = StartedRequest(attempt=attempt, container_id=handle).model_dump(mode="json")
        self._enqueue("started", task_id, attempt, payload)

    def report_result(self, task_id: UUID, attempt: int, request: ResultRequest) -> None:
        self._enqueue("result", task_id, attempt, request.to_payload())

    def _enqueue(
        self,
        kind: Literal["started", "result"],
        task_id: UUID,
        attempt: int,
        payload: dict[str, Any],
    ) -> None:
        self._queue.append(
            PendingDelivery(
                kind=kind,
                task_id=task_id,
                attempt=attempt,
                payload=payload,
                created_at=datetime.now(UTC),
            )
        )
        while len(self._queue) > self._max_entries:
            dropped = self._queue.popleft()
            self._metrics.increment("deliveries_dropped_count")
            _log.error("delivery.dropped_overflow", kind=dropped.kind, task_id=str(dropped.task_id))
            self._settle(dropped)
        if kind == "result":
            self._persist(
                force=True
            )  # a result must survive an agent crash before its first attempt
        self._wake.set()

    def start(self) -> None:
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="task-reporter")

    async def drain(self, timeout_seconds: float) -> bool:
        """Wait until every report is acknowledged or `timeout_seconds` passes."""
        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while self._queue and asyncio.get_running_loop().time() < deadline:
            self._wake.set()
            await asyncio.sleep(0.05)
        return not self._queue

    async def stop(self, timeout_seconds: float) -> None:
        await self.drain(timeout_seconds)
        self._stop_event.set()
        self._wake.set()
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._persist(force=True)

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            if not self._queue:
                await self._wake.wait()
                self._wake.clear()
                continue
            if await self._deliver_head():
                continue
            delay = self._policy.delay(max(1, self._failures))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)

    async def _deliver_head(self) -> bool:
        item = self._queue[0]
        try:
            await retry_async(
                lambda: self._send(item),
                self._policy,
                name=f"deliver_{item.kind}",
                on_retry=self._count_retry,
                sleep=self._sleep,
            )
        except AuthenticationRejected:
            self._failed(item, "authentication_rejected")
            if self._on_auth_lost is not None:
                self._on_auth_lost()
            return False
        except CoordinatorUnavailable as error:
            self._failed(item, error.code)
            return False
        except ApiError as error:
            self._queue.popleft()
            self._metrics.increment("deliveries_dropped_count")
            _log.warning(
                "delivery.rejected",
                kind=item.kind,
                task_id=str(item.task_id),
                attempt=item.attempt,
                status=error.status_code,
                error_code=error.error_code,
            )
            self._settle(item)
            self._persist()
            return True
        self._queue.popleft()
        self._failures = 0
        self._settle(item)
        self._persist()
        return True

    async def _send(self, item: PendingDelivery) -> None:
        if item.kind == "started":
            await self._api.report_started(
                item.task_id, StartedRequest.model_validate(item.payload)
            )
        else:
            await self._api.report_result(item.task_id, ResultRequest.model_validate(item.payload))

    def _count_retry(self, event: RetryEvent) -> None:
        self._metrics.increment("retry_count")
        _log.warning("delivery.retry", attempt=event.attempt, delay_seconds=round(event.delay, 3))

    def _failed(self, item: PendingDelivery, reason: str) -> None:
        item.attempts += 1
        self._failures += 1
        if item.kind == "result":
            self._metrics.increment("result_delivery_failures")
        _log.warning(
            "delivery.failed",
            kind=item.kind,
            task_id=str(item.task_id),
            reason=reason,
            queued=len(self._queue),
        )
        self._persist(force=True)

    def _settle(self, item: PendingDelivery) -> None:
        if item.kind == "result" and self._on_settled is not None:
            self._on_settled(item.task_id, item.attempt)

    def _persist(self, *, force: bool = False) -> None:
        """Entries only touch the disk once a delivery failed, or when stale entries must be cleared."""
        if not force and not self._persisted:
            return
        self._store.state.pending_deliveries = list(self._queue)
        self._persisted = bool(self._queue)
        self._store.save()
