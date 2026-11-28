import asyncio
import contextlib
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from nexora_agent import __version__
from nexora_agent.app.identity import NodeIdentity
from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryEvent, RetryPolicy, Sleep, retry_async
from nexora_agent.collectors.snapshot import HardwareCollector, NodeHardwareSnapshot
from nexora_agent.communication.api_client import ApiClient
from nexora_agent.communication.models import RegistrationRequest, RegistrationResponse
from nexora_agent.exceptions import (
    AgentError,
    ApiError,
    AuthenticationRejected,
    RegistrationFailure,
)
from nexora_agent.logging.logger import bind_log_context, get_logger
from nexora_agent.state.local_store import LocalStore, StoredNode
from nexora_agent.state.node_state import NodeRuntimeState, NodeStateMachine

_log = get_logger(__name__)


class _ShutdownRequested(AgentError):
    code = "registration_aborted"


def build_registration_request(
    snapshot: NodeHardwareSnapshot, node_name: str
) -> RegistrationRequest:
    return RegistrationRequest(
        machine_id=snapshot.system.machine_id,
        hostname=node_name,
        ip_address=snapshot.network.primary_ip,
        os_type=snapshot.system.os_type,
        os_version=snapshot.system.os_version,
        arch=snapshot.system.arch,
        cpu_cores=snapshot.cpu.logical_count,
        ram_total_mib=max(64, snapshot.memory.total_mib),
        gpu_present=snapshot.gpu.present,
        gpu_model=snapshot.gpu.model if snapshot.gpu.present else None,
        docker_available=snapshot.docker.available,
        agent_version=__version__,
    )


class NodeRegistrationService:
    """Discover, register, persist and enter ONLINE; retries until the coordinator answers."""

    def __init__(
        self,
        api: ApiClient,
        collector: HardwareCollector,
        identity: NodeIdentity,
        store: LocalStore,
        state: NodeStateMachine,
        metrics: RuntimeMetrics,
        policy: RetryPolicy,
        coordinator_url: str,
        *,
        on_registered: Callable[[RegistrationResponse, NodeHardwareSnapshot], None] | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._api = api
        self._collector = collector
        self._identity = identity
        self._store = store
        self._state = state
        self._metrics = metrics
        self._policy = policy
        self._coordinator_url = coordinator_url
        self._on_registered = on_registered
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self.snapshot: NodeHardwareSnapshot | None = None
        self.last_response: RegistrationResponse | None = None

    async def discover(self) -> NodeHardwareSnapshot:
        self.snapshot = await asyncio.to_thread(self._collector.collect)
        for warning in self.snapshot.warnings:
            _log.warning("discovery.degraded", detail=warning)
        self._identity.machine_id = self.snapshot.system.machine_id
        return self.snapshot

    async def register(
        self, stop: asyncio.Event | None = None, *, refresh: bool = True
    ) -> RegistrationResponse:
        async with self._lock:
            return await self._register(stop, refresh)

    async def _register(self, stop: asyncio.Event | None, refresh: bool) -> RegistrationResponse:
        self._state.ensure(NodeRuntimeState.REGISTERING, "registration started")
        snapshot = (
            self.snapshot if self.snapshot is not None and not refresh else await self.discover()
        )
        request = build_registration_request(snapshot, self._identity.node_name)

        async def attempt() -> RegistrationResponse:
            self._state.ensure(NodeRuntimeState.REGISTERING, "registration attempt")
            return await self._api.register(request)

        async def interruptible_sleep(delay: float) -> None:
            if stop is None:
                await self._sleep(delay)
                return
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)
            if stop.is_set():
                raise _ShutdownRequested("registration aborted by shutdown")

        try:
            response = await retry_async(
                attempt,
                self._policy,
                name="registration",
                on_retry=self._retrying,
                sleep=interruptible_sleep,
            )
        except _ShutdownRequested as error:
            self._state.ensure(NodeRuntimeState.OFFLINE, "shutdown during registration")
            raise RegistrationFailure(error.message, retryable=False) from error
        except AuthenticationRejected as error:
            self._fail("the join token was rejected by the coordinator", error)
            raise RegistrationFailure(
                "the join token was rejected by the coordinator", code="join_token_rejected"
            ) from error
        except ApiError as error:
            self._fail("the coordinator rejected the registration", error)
            raise RegistrationFailure(
                f"the coordinator rejected the registration: {error.message}",
                status_code=error.status_code,
                error_code=error.error_code,
            ) from error
        except AgentError as error:
            # Attempts exhausted on a bounded policy: stay OFFLINE and let the caller decide.
            self._state.ensure(NodeRuntimeState.OFFLINE, f"registration failed: {error.code}")
            raise RegistrationFailure(error.message, cause=error.code, retryable=True) from error
        self._complete(response, snapshot)
        return response

    def _retrying(self, event: RetryEvent) -> None:
        self._metrics.increment("retry_count")
        self._state.ensure(NodeRuntimeState.OFFLINE, "coordinator unavailable during registration")
        _log.warning(
            "registration.retry",
            attempt=event.attempt,
            delay_seconds=round(event.delay, 3),
            error=str(event.error),
        )

    def _fail(self, reason: str, error: AgentError) -> None:
        _log.error("registration.rejected", reason=reason, error_code=error.code)
        self._state.ensure(NodeRuntimeState.ERROR, reason)

    def _complete(self, response: RegistrationResponse, snapshot: NodeHardwareSnapshot) -> None:
        previous = self._store.state.node
        node_id: UUID = response.node.id
        if previous is not None and previous.node_id != node_id:
            _log.warning(
                "registration.node_id_changed", previous=str(previous.node_id), current=str(node_id)
            )
        now = datetime.now(UTC)
        self._identity.node_id = node_id
        self._api.set_node_token(response.node_token)
        self._store.state.node = StoredNode(
            node_id=node_id,
            node_name=self._identity.node_name,
            coordinator_url=self._coordinator_url,
            registered_at=now,
        )
        self._store.state.last_registration_at = now
        self._store.save()
        self._metrics.increment("registration_count")
        self.last_response = response
        bind_log_context(node_id=str(node_id), node_name=self._identity.node_name)
        self._state.transition(NodeRuntimeState.ONLINE, "registration accepted")
        _log.info(
            "registration.succeeded",
            heartbeat_interval_seconds=response.config.heartbeat_interval_seconds,
            cpu_cores=snapshot.cpu.logical_count,
            ram_total_mib=snapshot.memory.total_mib,
            gpu_present=snapshot.gpu.present,
            docker_available=snapshot.docker.available,
        )
        if self._on_registered is not None:
            self._on_registered(response, snapshot)
