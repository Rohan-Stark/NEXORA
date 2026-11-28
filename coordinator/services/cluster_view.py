import uuid
from collections.abc import Collection, Sequence
from decimal import Decimal

from nexora_coordinator.domain.enums import NodeStatus, OsType
from nexora_coordinator.domain.models import Node
from nexora_coordinator.domain.readmodels import AllocationData, NodeView, Page
from nexora_coordinator.services.heartbeat_service import HeartbeatService
from nexora_coordinator.services.node_service import NodeService
from nexora_coordinator.services.task_service import TaskService

_EMPTY_ALLOCATION = AllocationData(Decimal(0), 0, False, 0)


class ClusterViewService:
    """Read model for the cluster: joins node records with live metrics and reserved resources.

    Composition lives here so the node, heartbeat and task services never read each other's tables.
    """

    def __init__(
        self, nodes: NodeService, heartbeats: HeartbeatService, tasks: TaskService
    ) -> None:
        self._nodes = nodes
        self._heartbeats = heartbeats
        self._tasks = tasks

    async def node_detail(self, node_id: uuid.UUID, scope: str, history_minutes: int) -> NodeView:
        node = await self._nodes.get_node(node_id, scope)
        return await self.view_of(node, history_minutes=history_minutes, with_active_ids=True)

    async def view_of(
        self, node: Node, *, history_minutes: int = 0, with_active_ids: bool = False
    ) -> NodeView:
        (view,) = await self._views([node], history_minutes, with_active_ids)
        return view

    async def list_nodes(
        self,
        *,
        scope: str,
        statuses: Collection[NodeStatus] | None,
        os_type: OsType | None,
        gpu_present: bool | None,
        cursor: str | None,
        limit: int,
    ) -> Page[NodeView]:
        page = await self._nodes.list_nodes(
            scope=scope,
            statuses=statuses,
            os_type=os_type,
            gpu_present=gpu_present,
            cursor=cursor,
            limit=limit,
        )
        views = await self._views(page.items, 0, False) if page.items else []
        return Page(items=views, next_cursor=page.next_cursor)

    async def _views(
        self, nodes: Sequence[Node], history_minutes: int, with_active_ids: bool
    ) -> list[NodeView]:
        ids = [node.id for node in nodes]
        metrics = await self._heartbeats.latest_metrics(nodes)
        allocations = await self._tasks.allocations_for_nodes(ids)
        views = []
        for node in nodes:
            history = (
                await self._heartbeats.history(node.id, history_minutes) if history_minutes else []
            )
            active = await self._tasks.active_task_ids(node.id) if with_active_ids else []
            views.append(
                NodeView(
                    node=node,
                    metrics=metrics.get(node.id),
                    allocation=allocations.get(node.id, _EMPTY_ALLOCATION),
                    metrics_history=history,
                    active_task_ids=active,
                )
            )
        return views
