import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from nexora_agent.app.health_server import HealthServer
from nexora_agent.app.identity import NodeIdentity
from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryPolicy
from nexora_agent.collectors.snapshot import HardwareCollector, NodeHardwareSnapshot
from nexora_agent.communication.api_client import ApiClient
from nexora_agent.communication.models import RegistrationResponse
from nexora_agent.config.settings import AgentSettings
from nexora_agent.execution.docker.docker_client import DockerClient
from nexora_agent.execution.engine import ExecutionEngine
from nexora_agent.execution.execution_manager import ExecutionManager
from nexora_agent.execution.local import LocalExecutionEngine
from nexora_agent.heartbeat.sampler import UsageSampler
from nexora_agent.heartbeat.service import HeartbeatService
from nexora_agent.logging.streamer import LogLimits, LogStreamer
from nexora_agent.runtime.manager import RuntimeManager
from nexora_agent.runtime.registry import TaskRegistry
from nexora_agent.services.polling import TaskPollingService
from nexora_agent.services.registration import NodeRegistrationService
from nexora_agent.services.reporting import TaskReporter
from nexora_agent.state.local_store import LocalStore
from nexora_agent.state.node_state import NodeStateMachine

INLINE_DELIVERY_ATTEMPTS = 3


@dataclass
class AgentContainer:
    """Every collaborator of the agent, wired once (dependency injection root)."""

    settings: AgentSettings
    identity: NodeIdentity
    store: LocalStore
    state: NodeStateMachine
    metrics: RuntimeMetrics
    api: ApiClient
    registration: NodeRegistrationService
    heartbeat: HeartbeatService
    polling: TaskPollingService
    runtime: RuntimeManager
    reporter: TaskReporter
    streamer: LogStreamer
    sampler: UsageSampler
    health: HealthServer | None


def _node_name(settings: AgentSettings) -> str:
    if settings.node_name:
        return settings.node_name
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in socket.gethostname())
    return cleaned.strip() or "unknown-host"


def build_engine(
    settings: AgentSettings, metrics: RuntimeMetrics, *, docker_client: DockerClient | None = None
) -> ExecutionEngine:
    """Docker containers by default; local processes only when explicitly selected (development)."""
    if settings.execution_engine == "local":
        return LocalExecutionEngine(
            kill_grace_seconds=settings.kill_grace_seconds,
            capture_bytes=settings.task_output_capture_bytes,
        )
    return ExecutionManager.from_settings(settings, metrics, client=docker_client)


def build_container(
    settings: AgentSettings,
    *,
    engine: ExecutionEngine | None = None,
    api: ApiClient | None = None,
    docker_client: DockerClient | None = None,
) -> AgentContainer:
    metrics = RuntimeMetrics()
    identity = NodeIdentity(node_name=_node_name(settings), tags=list(settings.node_tags))
    store = LocalStore(settings.state_dir)
    state = NodeStateMachine()
    work_dir = settings.state_dir / "work"

    base = RetryPolicy(
        settings.retry_max_attempts,
        settings.retry_base_delay,
        settings.retry_max_delay,
        jitter=settings.retry_jitter,
    )
    registration_policy = base.with_attempts(None)
    delivery_policy = base.with_attempts(min(INLINE_DELIVERY_ATTEMPTS, settings.retry_max_attempts))
    heartbeat_ceiling = max(0.1, min(settings.retry_max_delay, settings.heartbeat_interval / 2))
    heartbeat_policy = RetryPolicy(
        min(INLINE_DELIVERY_ATTEMPTS, settings.retry_max_attempts),
        min(settings.retry_base_delay, heartbeat_ceiling),
        heartbeat_ceiling,
        jitter=settings.retry_jitter,
    )

    client = api or ApiClient(
        settings.coordinator_url,
        settings.join_token,
        connect_timeout=settings.http_connect_timeout,
        timeout=settings.http_timeout,
    )
    collector = HardwareCollector(
        work_dir,
        settings.state_dir,
        coordinator_host=urlsplit(settings.coordinator_url).hostname,
    )
    sampler = UsageSampler(work_dir, gpu_present=False)
    registry = TaskRegistry()
    reporter = TaskReporter(
        client, store, metrics, delivery_policy, max_entries=settings.outbox_max_entries
    )
    streamer = LogStreamer(
        client,
        store,
        metrics,
        base,
        flush_interval=settings.log_flush_interval,
        max_pending_entries=settings.log_max_pending_entries,
    )
    runtime = RuntimeManager(
        settings,
        identity,
        state,
        engine or build_engine(settings, metrics, docker_client=docker_client),
        reporter,
        streamer,
        store,
        registry,
        metrics,
    )
    heartbeat = HeartbeatService(
        client,
        sampler,
        identity,
        runtime.active_tasks,
        metrics,
        heartbeat_policy,
        settings.heartbeat_interval,
        runtime,
    )
    polling = TaskPollingService(runtime, require_command=settings.execution_engine == "local")
    heartbeat.add_listener(polling)

    def configure(response: RegistrationResponse, snapshot: NodeHardwareSnapshot) -> None:
        """Apply what registration taught the agent about this machine and the coordinator."""
        sampler.gpu_present = snapshot.gpu.present
        heartbeat.apply_server_limits(response.config.offline_after_seconds)
        streamer.limits = LogLimits(
            max_entries=response.config.log_batch_max_entries,
            max_batch_bytes=response.config.log_batch_max_bytes,
            max_message_bytes=response.config.log_message_max_bytes,
        )

    registration = NodeRegistrationService(
        client,
        collector,
        identity,
        store,
        state,
        metrics,
        registration_policy,
        settings.coordinator_url,
        on_registered=configure,
    )
    runtime.bind_registration(lambda: registration.register(refresh=True))
    runtime.bind_poll_trigger(heartbeat.poll_now)
    runtime.bind_health_extra(
        lambda: {
            "heartbeat": {
                "interval_seconds": heartbeat.interval_seconds,
                "sequence": heartbeat.sequence,
                "consecutive_failures": heartbeat.consecutive_failures,
                "last_sent_at": heartbeat.last_sent_at.isoformat()
                if heartbeat.last_sent_at
                else None,
            }
        }
    )
    reporter.bind(
        on_settled=runtime.on_result_settled, on_auth_lost=runtime.on_credentials_rejected
    )
    streamer.bind_auth_lost(runtime.on_credentials_rejected)

    health = (
        HealthServer(settings.health_host, settings.health_port, runtime.health, metrics.snapshot)
        if settings.health_enabled
        else None
    )
    return AgentContainer(
        settings=settings,
        identity=identity,
        store=store,
        state=state,
        metrics=metrics,
        api=client,
        registration=registration,
        heartbeat=heartbeat,
        polling=polling,
        runtime=runtime,
        reporter=reporter,
        streamer=streamer,
        sampler=sampler,
        health=health,
    )
