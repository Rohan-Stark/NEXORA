import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import sqlalchemy as sa
from fastapi import FastAPI

from nexora_coordinator import __version__
from nexora_coordinator.api.router import router
from nexora_coordinator.app.http import install_http_layer
from nexora_coordinator.core.clock import Clock, SystemClock
from nexora_coordinator.core.config import Settings, load_settings
from nexora_coordinator.core.discovery import DiscoveryResponder
from nexora_coordinator.core.logger import configure_logging, get_logger
from nexora_coordinator.database.connection import create_engine
from nexora_coordinator.database.redis_client import create_redis
from nexora_coordinator.database.session import create_session_factory
from nexora_coordinator.database.unit_of_work import UnitOfWorkFactory
from nexora_coordinator.dependencies.container import Container
from nexora_coordinator.events.bus import EventPublisher, log_event
from nexora_coordinator.events.types import DomainEvent, TaskCreated
from nexora_coordinator.repositories.live_state import LiveStateRepository
from nexora_coordinator.services.cluster_summary import ClusterSummaryService
from nexora_coordinator.services.cluster_view import ClusterViewService
from nexora_coordinator.services.health_service import HealthService
from nexora_coordinator.services.heartbeat_service import HeartbeatService
from nexora_coordinator.services.invite_service import InviteService
from nexora_coordinator.services.liveness import LivenessSweeper
from nexora_coordinator.services.log_service import LogService
from nexora_coordinator.services.node_service import NodeService
from nexora_coordinator.services.scheduler import (
    FailoverManager,
    SchedulerMetrics,
    SchedulerService,
)
from nexora_coordinator.services.task_service import TaskService

DESCRIPTION = """
Control plane of Nexora: node registration, heartbeats, task management, scheduling and log collection.

Agents authenticate with a **join token** (registration only) and a per-node **node token**.
Operators use the **operator token**. The coordinator never connects to agents; work is delivered in
heartbeat responses.
"""

OPENAPI_TAGS = [
    {"name": "nodes", "description": "Node registration, heartbeats and cluster state."},
    {"name": "tasks", "description": "Task submission, agent reports and logs."},
    {"name": "scheduler", "description": "Placement decisions, explanations, history and metrics."},
    {"name": "cluster", "description": "Aggregated cluster state for the operations console."},
    {"name": "invites", "description": "Server-initiated device connect invites and nearby waiting devices."},
    {"name": "health", "description": "Liveness and readiness."},
]

_log = get_logger(__name__)
SCHEMA_REVISION = (
    "0005"  # the Alembic head this code needs; a unit test compares it with the scripts
)


def build_container(settings: Settings, clock: Clock) -> Container:
    engine = create_engine(settings)
    redis = create_redis(settings)
    publisher = EventPublisher()
    publisher.subscribe_all(log_event)
    uow_factory = UnitOfWorkFactory(create_session_factory(engine), publisher)
    live = LiveStateRepository(
        redis, settings.redis_key_prefix, settings.liveness_offline_after_seconds
    )

    nodes = NodeService(uow_factory, settings, clock, TaskService.active_count)
    tasks = TaskService(uow_factory, nodes, settings, clock)
    heartbeats = HeartbeatService(uow_factory, nodes, tasks, live, settings, clock)
    logs = LogService(uow_factory, tasks, settings, clock)
    cluster = ClusterViewService(nodes, heartbeats, tasks)
    sweeper = LivenessSweeper(uow_factory, nodes, tasks, live, settings, clock)
    scheduler_metrics = SchedulerMetrics()
    failover = FailoverManager(tasks, nodes, heartbeats, settings, clock)
    scheduler = SchedulerService(
        uow_factory, tasks, nodes, heartbeats, failover, settings, clock, scheduler_metrics
    )

    async def wake_scheduler(event: DomainEvent) -> None:
        scheduler.wake()

    publisher.subscribe(TaskCreated, wake_scheduler)

    health = HealthService(__version__, clock, settings.dependency_check_timeout_seconds)

    async def check_postgres() -> None:
        async with engine.connect() as connection:
            revision = await connection.scalar(sa.text("SELECT version_num FROM alembic_version"))
            if revision != SCHEMA_REVISION:
                raise RuntimeError("Coordinator schema revision does not match the application")

    health.register("postgres", check_postgres)
    health.register("redis", live.ping)

    return Container(
        settings=settings,
        clock=clock,
        engine=engine,
        redis=redis,
        publisher=publisher,
        uow_factory=uow_factory,
        nodes=nodes,
        heartbeats=heartbeats,
        tasks=tasks,
        logs=logs,
        cluster=cluster,
        health=health,
        sweeper=sweeper,
        scheduler=scheduler,
        cluster_summary=ClusterSummaryService(uow_factory, heartbeats, settings, clock),
        invites=InviteService(uow_factory, settings, clock),
    )


def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
    """Application factory. Settings are validated here, so a bad configuration stops the boot."""
    settings = settings or load_settings()
    clock = clock or SystemClock()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level, __version__)
        container = build_container(settings, clock)
        app.state.container = container
        stop = asyncio.Event()
        sweeper_task: asyncio.Task[None] | None = None
        scheduler_task: asyncio.Task[None] | None = None
        discovery: DiscoveryResponder | None = None
        try:
            report = await container.health.report("ready")
            checks = report.checks or {}
            if checks.get("postgres") != "ok":
                raise RuntimeError(
                    "PostgreSQL is unavailable or not migrated to the coordinator revision"
                )
            if checks.get("redis") != "ok":
                _log.warning("startup.redis_unavailable", detail="running degraded")
            _log.info(
                "startup.complete", app_env=settings.app_env, api_version=settings.api_version
            )
            if settings.liveness_sweeper_enabled:
                sweeper_task = asyncio.create_task(container.sweeper.run(stop))
            if settings.scheduler_enabled:
                scheduler_task = asyncio.create_task(container.scheduler.run(stop))
            if settings.discovery_enabled:
                discovery = DiscoveryResponder(
                    settings.discovery_port, settings.http_port, settings.api_version
                )
                await discovery.start()
            yield
        finally:
            stop.set()
            container.scheduler.wake()
            if discovery is not None:
                await discovery.stop()
            for background in (sweeper_task, scheduler_task):
                if background is not None:
                    with contextlib.suppress(asyncio.CancelledError):
                        await background
            await container.redis.aclose()
            await container.engine.dispose()
            _log.info("shutdown.complete")

    app = FastAPI(
        title="Nexora Coordinator",
        summary="Control plane of the Nexora compute fabric",
        description=DESCRIPTION,
        version=settings.api_version,
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        swagger_ui_parameters={"persistAuthorization": False},
        lifespan=lifespan,
    )
    app.include_router(router)
    install_http_layer(
        app,
        api_version=settings.api_version,
        slow_threshold_ms=settings.slow_request_threshold_ms,
        default_body_limit=settings.http_max_body_bytes,
        log_batch_body_limit=settings.logs_batch_max_bytes,
    )
    return app
