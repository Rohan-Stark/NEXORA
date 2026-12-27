from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from nexora_coordinator.api.responses import error_responses
from nexora_coordinator.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from nexora_coordinator.dependencies.auth import (
    ContainerDep,
    JoinPrincipal,
    NodeAuth,
    OperatorPrincipal,
)
from nexora_coordinator.domain.enums import NodeStatus, OsType
from nexora_coordinator.schemas.common import Page
from nexora_coordinator.schemas.nodes import (
    AgentConfig,
    HeartbeatRequest,
    HeartbeatResponse,
    NodeDetail,
    NodeRegisterRequest,
    NodeRegisterResponse,
    NodeSummary,
    StopOrder,
    TaskAssignment,
)

router = APIRouter(tags=["nodes"])


@router.post(
    "/nodes/register",
    summary="Register a node",
    description="Creates the node, or re-registers the same machine and rotates its token. "
    "Returns 201 for a new node and 200 for re-registration.",
    response_model=NodeRegisterResponse,
    status_code=201,
    responses={200: {"model": NodeRegisterResponse}, **error_responses(400, 401, 422, 503)},
)
async def register_node(
    body: NodeRegisterRequest,
    response: Response,
    principal: JoinPrincipal,
    container: ContainerDep,
) -> NodeRegisterResponse:
    result = await container.nodes.register(
        body, principal.scope, invite_id=principal.invite_id
    )
    view = await container.cluster.view_of(result.node, with_active_ids=True)
    settings = container.settings
    response.status_code = 201 if result.created else 200
    return NodeRegisterResponse(
        node=NodeDetail.from_view(view),
        node_token=result.token,
        config=AgentConfig(
            heartbeat_interval_seconds=settings.agent_heartbeat_interval_seconds,
            offline_after_seconds=settings.liveness_offline_after_seconds,
            log_batch_max_entries=settings.logs_batch_max_entries,
            log_batch_max_bytes=settings.logs_batch_max_bytes,
            log_message_max_bytes=settings.logs_message_max_bytes,
        ),
        server_time=container.clock.now(),
    )


@router.post(
    "/nodes/heartbeat",
    summary="Submit a heartbeat",
    description="Reports measured usage and running tasks. The response carries new assignments "
    "and stop orders for the agent (the coordinator never connects to agents).",
    response_model=HeartbeatResponse,
    responses=error_responses(400, 401, 403, 404, 422, 503),
)
async def heartbeat(
    body: HeartbeatRequest, principal: NodeAuth, container: ContainerDep
) -> HeartbeatResponse:
    outcome = await container.heartbeats.process(principal.node, body)
    return HeartbeatResponse(
        server_time=container.clock.now(),
        node_status=outcome.node_status,
        heartbeat_interval_seconds=container.settings.agent_heartbeat_interval_seconds,
        assignments=[TaskAssignment.from_data(item) for item in outcome.assignments],
        stop_tasks=[StopOrder.from_data(item) for item in outcome.stops],
    )


@router.get(
    "/nodes",
    summary="List nodes",
    response_model=Page[NodeSummary],
    responses=error_responses(401, 422, 503),
)
async def list_nodes(
    principal: OperatorPrincipal,
    container: ContainerDep,
    status_filter: Annotated[list[NodeStatus] | None, Query(alias="status")] = None,
    os_type: OsType | None = None,
    gpu_present: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: str | None = None,
) -> Page[NodeSummary]:
    page = await container.cluster.list_nodes(
        scope=principal.scope,
        statuses=status_filter,
        os_type=os_type,
        gpu_present=gpu_present,
        cursor=cursor,
        limit=limit,
    )
    return Page(
        items=[NodeSummary.from_view(view) for view in page.items], next_cursor=page.next_cursor
    )


@router.get(
    "/nodes/{id}",
    summary="Get a node",
    response_model=NodeDetail,
    responses=error_responses(401, 404, 422, 503),
)
async def get_node(
    id: UUID,
    principal: OperatorPrincipal,
    container: ContainerDep,
    history_minutes: Annotated[int, Query(ge=0, le=1440)] = 0,
) -> NodeDetail:
    view = await container.cluster.node_detail(id, principal.scope, history_minutes)
    return NodeDetail.from_view(view)
