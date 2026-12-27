from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.database.unit_of_work import UnitOfWorkFactory
from nexora_coordinator.events.bus import EventPublisher
from nexora_coordinator.services.cluster_summary import ClusterSummaryService
from nexora_coordinator.services.cluster_view import ClusterViewService
from nexora_coordinator.services.health_service import HealthService
from nexora_coordinator.services.heartbeat_service import HeartbeatService
from nexora_coordinator.services.invite_service import InviteService
from nexora_coordinator.services.liveness import LivenessSweeper
from nexora_coordinator.services.log_service import LogService
from nexora_coordinator.services.node_service import NodeService
from nexora_coordinator.services.scheduler import SchedulerService
from nexora_coordinator.services.task_service import TaskService


@dataclass(slots=True)
class Container:
    """Everything a request needs, built once at startup and reached through FastAPI dependencies."""

    settings: Settings
    clock: Clock
    engine: AsyncEngine
    redis: Redis
    publisher: EventPublisher
    uow_factory: UnitOfWorkFactory
    nodes: NodeService
    heartbeats: HeartbeatService
    tasks: TaskService
    logs: LogService
    cluster: ClusterViewService
    health: HealthService
    sweeper: LivenessSweeper
    scheduler: SchedulerService
    cluster_summary: ClusterSummaryService
    invites: InviteService
