import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from redis.exceptions import RedisError

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.core.exceptions import Forbidden, InvalidToken, ValidationFailed
from nexora_coordinator.core.logger import get_logger
from nexora_coordinator.database.unit_of_work import UnitOfWorkFactory
from nexora_coordinator.domain.enums import NodeStatus
from nexora_coordinator.domain.models import Heartbeat, Node
from nexora_coordinator.domain.readmodels import AssignmentData, MetricsData, StopData
from nexora_coordinator.repositories.live_state import LiveState, LiveStateRepository
from nexora_coordinator.schemas.nodes import HeartbeatRequest
from nexora_coordinator.services.node_service import NodeService
from nexora_coordinator.services.task_service import TaskService

_log = get_logger(__name__)
MAX_HISTORY_SAMPLES = 2880


@dataclass(frozen=True, slots=True)
class HeartbeatOutcome:
    node_status: NodeStatus
    assignments: list[AssignmentData]
    stops: list[StopData]


def should_persist(
    *,
    now: datetime,
    persisted_at: datetime | None,
    interval_seconds: int,
    docker_changed: bool,
    node_offline: bool,
) -> bool:
    """A sample row is stored at most once per interval, or at once when node state changes (DM-0017)."""
    if node_offline or docker_changed or persisted_at is None:
        return True
    return now - persisted_at >= timedelta(seconds=interval_seconds)


def _decimal(value: float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


class HeartbeatService:
    """Heartbeat intake: live state in Redis, sampled persistence, liveness and reconciliation."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        nodes: NodeService,
        tasks: TaskService,
        live: LiveStateRepository,
        settings: Settings,
        clock: Clock,
    ) -> None:
        self._uow_factory = uow_factory
        self._nodes = nodes
        self._tasks = tasks
        self._live = live
        self._settings = settings
        self._clock = clock

    async def process(self, node: Node, request: HeartbeatRequest) -> HeartbeatOutcome:
        if request.node_id != node.id:
            raise Forbidden("The heartbeat identifies a different node")
        session_id = str(request.session_id)
        redis_ok = True
        live: LiveState | None = None
        async with self._uow_factory() as uow:
            locked = await self._nodes.lock(uow, node.id)
            if locked.token_hash != node.token_hash:
                raise InvalidToken()
            node = locked
            now = self._clock.now()
            if request.gpu_usage_percent is not None and not node.gpu_present:
                raise ValidationFailed(
                    field="gpu_usage_percent", problem="must be null when the node has no GPU"
                )
            try:
                live = await self._live.get(node.id)
            except RedisError:
                redis_ok = False
            duplicate = (
                live is not None
                and live.session_id == session_id
                and request.sequence <= live.sequence
            )
            previous = live.misses if live and live.session_id == session_id else {}
            reconciliation = await self._tasks.reconcile(
                uow, node, request.active_tasks, previous if redis_ok and not duplicate else None
            )
            persisted_at = live.persisted_at if live else None
            if persisted_at is None or now - persisted_at >= timedelta(
                seconds=self._settings.liveness_persist_interval_seconds
            ):
                persisted_at = await uow.heartbeats.latest_recorded_at(node.id)
            persist = False
            if not duplicate:
                persist = should_persist(
                    now=now,
                    persisted_at=persisted_at,
                    interval_seconds=self._settings.liveness_persist_interval_seconds,
                    docker_changed=request.docker_available != node.docker_available,
                    node_offline=node.status is NodeStatus.OFFLINE,
                )
                if persist:
                    await uow.heartbeats.add(
                        Heartbeat(
                            node_id=node.id,
                            cpu_usage_percent=_decimal(request.cpu_usage_percent),
                            ram_usage_percent=_decimal(request.ram_usage_percent),
                            gpu_usage_percent=(
                                _decimal(request.gpu_usage_percent)
                                if request.gpu_usage_percent is not None
                                else None
                            ),
                            disk_usage_percent=_decimal(request.disk_usage_percent),
                            recorded_at=now,
                        )
                    )
            if not redis_ok:
                _log.warning("heartbeat.redis_unavailable", node_id=str(node.id))

            if not duplicate:
                await self._nodes.record_liveness(
                    uow,
                    node,
                    persist=persist or not redis_ok,
                    docker_available=request.docker_available,
                    active_task_count=reconciliation.active_count,
                )
            await self._nodes.set_activity(uow, node.id, reconciliation.active_count)
            fresh = await uow.nodes.get(node.id)
            if fresh is None:
                raise RuntimeError("node disappeared during heartbeat")
            await uow.commit()
        if redis_ok and not duplicate:
            await self._publish(
                node.id,
                LiveState(
                    now,
                    session_id,
                    request.sequence,
                    request.cpu_usage_percent,
                    request.ram_usage_percent,
                    request.gpu_usage_percent,
                    request.disk_usage_percent,
                    request.docker_available,
                    now if persist else persisted_at,
                    reconciliation.misses,
                ),
                persist,
            )
        return HeartbeatOutcome(fresh.status, reconciliation.assignments, reconciliation.stops)

    async def _publish(self, node_id: uuid.UUID, state: LiveState, persisted: bool) -> None:
        try:
            await self._live.put(node_id, state)
        except RedisError:
            _log.warning("heartbeat.redis_unavailable", node_id=str(node_id))
            if not persisted:
                async with self._uow_factory() as uow:
                    current = await self._nodes.lock(uow, node_id)
                    if current.last_seen_at < state.received_at:
                        await uow.nodes.update_liveness(
                            node_id, now=state.received_at, docker_available=None
                        )
                    await uow.commit()

    async def latest_metrics(self, nodes: Sequence[Node]) -> dict[uuid.UUID, MetricsData]:
        """Latest sample per node: Redis when fresh, otherwise the last persisted row."""
        ids = [node.id for node in nodes]
        found: dict[uuid.UUID, MetricsData] = {}
        try:
            found = {
                key: state.metrics() for key, state in (await self._live.get_many(ids)).items()
            }
        except RedisError:
            _log.warning("heartbeat.redis_unavailable")
        missing = [node_id for node_id in ids if node_id not in found]
        if missing:
            async with self._uow_factory() as uow:
                rows = await uow.heartbeats.latest_for_nodes(missing)
            for node_id, row in rows.items():
                found[node_id] = _row_metrics(row)
        return found

    async def history(self, node_id: uuid.UUID, minutes: int) -> list[MetricsData]:
        if minutes <= 0:
            return []
        since = self._clock.now() - timedelta(minutes=minutes)
        async with self._uow_factory() as uow:
            rows = await uow.heartbeats.history(node_id, since, MAX_HISTORY_SAMPLES)
        return [_row_metrics(row) for row in rows]


def _row_metrics(row: Heartbeat) -> MetricsData:
    return MetricsData(
        cpu_usage_percent=float(row.cpu_usage_percent),
        ram_usage_percent=float(row.ram_usage_percent),
        gpu_usage_percent=float(row.gpu_usage_percent)
        if row.gpu_usage_percent is not None
        else None,
        disk_usage_percent=float(row.disk_usage_percent),
        recorded_at=row.recorded_at,
    )
