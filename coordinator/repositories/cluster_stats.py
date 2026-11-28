from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.enums import ACTIVE_TASK_STATUSES, NodeStatus, TaskStatus
from nexora_coordinator.domain.models import Node, PlacementHistory, Task


class ClusterStatsRepository:
    """Aggregate reads for the operations console; nothing here changes data."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def node_stats(self, scope: str) -> Sequence[sa.Row[Any]]:
        """Per status: node count, CPU cores, RAM MiB and GPU nodes."""
        statement = (
            sa.select(
                Node.status,
                sa.func.count(),
                sa.func.coalesce(sa.func.sum(Node.cpu_cores), 0),
                sa.func.coalesce(sa.func.sum(Node.ram_total_mib), 0),
                sa.func.coalesce(sa.func.sum(sa.case((Node.gpu_present, 1), else_=0)), 0),
            )
            .where(Node.owner_scope == scope)
            .group_by(Node.status)
        )
        return (await self._session.execute(statement)).all()

    async def task_counts(self, scope: str) -> dict[TaskStatus, int]:
        statement = (
            sa.select(Task.status, sa.func.count())
            .where(Task.owner_scope == scope)
            .group_by(Task.status)
        )
        return {status: int(count) for status, count in (await self._session.execute(statement))}

    async def reserved_on_live_nodes(self, scope: str) -> tuple[Decimal, int, int]:
        """CPU, memory and GPU task count reserved by active tasks on nodes that are not offline."""
        statement = (
            sa.select(
                sa.func.coalesce(sa.func.sum(Task.req_cpu_cores), 0),
                sa.func.coalesce(sa.func.sum(Task.req_memory_mib), 0),
                sa.func.coalesce(sa.func.sum(sa.case((Task.req_gpu, 1), else_=0)), 0),
            )
            .join(Node, Node.id == Task.assigned_node_id)
            .where(
                Task.owner_scope == scope,
                Task.status.in_(list(ACTIVE_TASK_STATUSES)),
                Node.status != NodeStatus.OFFLINE,
            )
        )
        cpu, memory, gpu = (await self._session.execute(statement)).one()
        return Decimal(cpu), int(memory), int(gpu)

    async def live_nodes(self, scope: str, limit: int) -> list[Node]:
        """Nodes not yet marked offline; the caller checks their live heartbeat time (Redis) for staleness."""
        statement = (
            sa.select(Node)
            .where(Node.owner_scope == scope, Node.status != NodeStatus.OFFLINE)
            .order_by(Node.last_seen_at, Node.id)
            .limit(limit)
        )
        return list((await self._session.execute(statement)).scalars())

    async def offline_nodes(self, scope: str, limit: int) -> list[Node]:
        statement = (
            sa.select(Node)
            .where(Node.owner_scope == scope, Node.status == NodeStatus.OFFLINE)
            .order_by(Node.status_changed_at.desc(), Node.id)
            .limit(limit)
        )
        return list((await self._session.execute(statement)).scalars())

    async def recovered_nodes(
        self, scope: str, since: datetime, min_gap_seconds: float, limit: int
    ) -> list[Node]:
        """Nodes that are alive and changed status recently, long after they first registered."""
        statement = (
            sa.select(Node)
            .where(
                Node.owner_scope == scope,
                Node.status != NodeStatus.OFFLINE,
                Node.status_changed_at >= since,
                sa.func.extract("epoch", Node.status_changed_at - Node.registered_at)
                > min_gap_seconds,
            )
            .order_by(Node.status_changed_at.desc(), Node.id)
            .limit(limit)
        )
        return list((await self._session.execute(statement)).scalars())

    async def recent_nodes(self, scope: str, limit: int) -> list[Node]:
        statement = (
            sa.select(Node)
            .where(Node.owner_scope == scope)
            .order_by(Node.registered_at.desc(), Node.id.desc())
            .limit(limit)
        )
        return list((await self._session.execute(statement)).scalars())

    async def recent_finished(
        self, scope: str, limit: int, *, failed_only: bool
    ) -> Sequence[sa.Row[Any]]:
        """Finished tasks, newest completion first, with the host that ran them."""
        statuses = [TaskStatus.FAILED] if failed_only else [TaskStatus.SUCCESS, TaskStatus.FAILED]
        statement = (
            sa.select(Task, Node.hostname)
            .outerjoin(Node, Node.id == Task.assigned_node_id)
            .where(Task.owner_scope == scope, Task.status.in_(statuses))
            .order_by(Task.completed_at.desc(), Task.id.desc())
            .limit(limit)
        )
        return (await self._session.execute(statement)).all()

    async def recent_placements(self, scope: str, limit: int) -> Sequence[sa.Row[Any]]:
        statement = (
            sa.select(
                PlacementHistory.id,
                PlacementHistory.task_id,
                Task.name,
                PlacementHistory.node_id,
                PlacementHistory.node_hostname,
                PlacementHistory.outcome,
                PlacementHistory.score,
                PlacementHistory.reason,
                PlacementHistory.decided_at,
            )
            .join(Task, Task.id == PlacementHistory.task_id)
            .where(Task.owner_scope == scope)
            .order_by(PlacementHistory.decided_at.desc(), PlacementHistory.id.desc())
            .limit(limit)
        )
        return (await self._session.execute(statement)).all()

    async def task_buckets(
        self, scope: str, moment: Any, since: datetime, bucket_seconds: int
    ) -> Sequence[sa.Row[Any]]:
        """Tasks per time bucket and status, by the given timestamp column (created or completed)."""
        bucket = sa.func.floor(sa.func.extract("epoch", moment) / bucket_seconds) * bucket_seconds
        statement = (
            sa.select(bucket.label("bucket"), Task.status, sa.func.count())
            .where(Task.owner_scope == scope, moment >= since)
            .group_by(bucket, Task.status)
        )
        return (await self._session.execute(statement)).all()

    async def placement_buckets(
        self, scope: str, since: datetime, bucket_seconds: int
    ) -> Sequence[sa.Row[Any]]:
        bucket = (
            sa.func.floor(sa.func.extract("epoch", PlacementHistory.decided_at) / bucket_seconds)
            * bucket_seconds
        )
        statement = (
            sa.select(bucket.label("bucket"), PlacementHistory.outcome, sa.func.count())
            .where(
                PlacementHistory.decided_at >= since,
                PlacementHistory.task_id.in_(sa.select(Task.id).where(Task.owner_scope == scope)),
            )
            .group_by(bucket, PlacementHistory.outcome)
        )
        return (await self._session.execute(statement)).all()
