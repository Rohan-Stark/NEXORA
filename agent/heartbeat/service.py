import asyncio
import contextlib
import random
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from nexora_agent.app.identity import NodeIdentity
from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryEvent, RetryPolicy, Sleep, retry_async
from nexora_agent.communication.api_client import ApiClient
from nexora_agent.communication.models import ActiveTaskRef, HeartbeatRequest, HeartbeatResponse
from nexora_agent.exceptions import AgentError, ApiError, AuthenticationRejected, HeartbeatFailure
from nexora_agent.heartbeat.sampler import UsageSampler
from nexora_agent.logging.logger import get_logger

_log = get_logger(__name__)
JITTER_FRACTION = 0.10
CREDENTIAL_STATUSES = frozenset({401, 403})


class HeartbeatObserver(Protocol):
    def on_heartbeat_success(self, response: HeartbeatResponse) -> None: ...

    def on_heartbeat_failure(self, error: AgentError, consecutive_failures: int) -> None: ...

    def on_credentials_rejected(self) -> None: ...


class HeartbeatListener(Protocol):
    async def handle_response(self, response: HeartbeatResponse) -> None: ...


class HeartbeatService:
    """Sends a heartbeat every interval (+/-10 %); the response also delivers assignments and stops."""

    def __init__(
        self,
        api: ApiClient,
        sampler: UsageSampler,
        identity: NodeIdentity,
        active_tasks: Callable[[], list[ActiveTaskRef]],
        metrics: RuntimeMetrics,
        policy: RetryPolicy,
        interval_seconds: float,
        observer: HeartbeatObserver,
        *,
        rng: random.Random | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._api = api
        self._sampler = sampler
        self._identity = identity
        self._active_tasks = active_tasks
        self._metrics = metrics
        self._policy = policy
        self._configured_interval = interval_seconds
        self.interval_seconds = interval_seconds
        self._observer = observer
        self._listeners: list[HeartbeatListener] = []
        self._rng = rng or random.Random()  # noqa: S311 - interval jitter only
        self._sleep = sleep
        self._wake = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.sequence = 0
        self.consecutive_failures = 0
        self.last_attempt_at: datetime | None = None
        self.last_sent_at: datetime | None = None

    def add_listener(self, listener: HeartbeatListener) -> None:
        self._listeners.append(listener)

    def apply_server_limits(self, offline_after_seconds: int) -> None:
        """Keep at least three heartbeats inside the coordinator's offline window."""
        ceiling = max(1.0, offline_after_seconds / 3)
        self.interval_seconds = min(self._configured_interval, ceiling)

    def poll_now(self) -> None:
        """Skip the remaining wait: the next heartbeat (and its task poll) happens immediately."""
        self._wake.set()

    def start(self) -> None:
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="heartbeat")

    async def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def beat(self) -> HeartbeatResponse:
        """One heartbeat with in-cycle retries; raises HeartbeatFailure when they are exhausted."""
        try:
            response = await retry_async(
                self._attempt,
                self._policy,
                name="heartbeat",
                on_retry=self._count_retry,
                sleep=self._sleep,
            )
        except AuthenticationRejected as error:
            self._failed(error, credentials=True)
            raise HeartbeatFailure(
                "the coordinator rejected the node credentials", cause=error.code
            ) from error
        except ApiError as error:
            self._failed(error, credentials=error.status_code in CREDENTIAL_STATUSES)
            raise HeartbeatFailure(error.message, cause=error.code) from error
        except AgentError as error:
            self._failed(error, credentials=False)
            raise HeartbeatFailure(error.message, cause=error.code) from error
        self.consecutive_failures = 0
        self._metrics.increment("heartbeat_success_count")
        self._observer.on_heartbeat_success(response)
        for listener in self._listeners:
            try:
                await listener.handle_response(response)
            except Exception:
                _log.exception("heartbeat.listener_failed", listener=type(listener).__name__)
        return response

    async def _attempt(self) -> HeartbeatResponse:
        sample = await asyncio.to_thread(self._sampler.sample)
        self.sequence += 1
        request = HeartbeatRequest(
            node_id=self._identity.require_node_id(),
            session_id=self._identity.session_id,
            sequence=self.sequence,
            cpu_usage_percent=sample.cpu_percent,
            ram_usage_percent=sample.ram_percent,
            gpu_usage_percent=sample.gpu_percent,
            disk_usage_percent=sample.disk_percent,
            docker_available=sample.docker_available,
            active_tasks=self._active_tasks(),
        )
        self.last_attempt_at = datetime.now(UTC)
        response = await self._api.send_heartbeat(request)
        self.last_sent_at = datetime.now(UTC)
        return response

    def _count_retry(self, event: RetryEvent) -> None:
        self._metrics.increment("retry_count")
        _log.warning(
            "heartbeat.retry",
            attempt=event.attempt,
            delay_seconds=round(event.delay, 3),
            error=str(event.error),
        )

    def _failed(self, error: AgentError, *, credentials: bool) -> None:
        self.consecutive_failures += 1
        self._metrics.increment("heartbeat_failure_count")
        _log.error(
            "heartbeat.failed",
            error_code=error.code,
            message=error.message,
            consecutive_failures=self.consecutive_failures,
            credentials_rejected=credentials,
        )
        if credentials:
            self._observer.on_credentials_rejected()
        self._observer.on_heartbeat_failure(error, self.consecutive_failures)

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            began = time.monotonic()
            try:
                await self.beat()
            except HeartbeatFailure:
                pass  # already logged and counted in beat()
            except Exception:
                _log.exception("heartbeat.unexpected_error")
            if self._stop_event.is_set():
                break
            jitter = 1.0 + self._rng.uniform(-JITTER_FRACTION, JITTER_FRACTION)
            wait = max(0.0, self.interval_seconds * jitter - (time.monotonic() - began))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=wait)
            self._wake.clear()
