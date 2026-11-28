from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response

from nexora_coordinator.api.responses import error_responses
from nexora_coordinator.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from nexora_coordinator.dependencies.auth import ContainerDep, NodeAuth, OperatorPrincipal
from nexora_coordinator.domain.enums import LogLevel, LogStream, TaskStatus
from nexora_coordinator.schemas.common import Page, UtcDatetime
from nexora_coordinator.schemas.logs import LogBatchRequest, LogBatchResponse, LogPage
from nexora_coordinator.schemas.tasks import (
    TaskCreateRequest,
    TaskDetail,
    TaskResultRequest,
    TaskResultResponse,
    TaskStartedRequest,
    TaskStartedResponse,
    TaskSummary,
)

router = APIRouter(tags=["tasks"])


@router.post(
    "/tasks",
    summary="Submit a task",
    description="Persists the task as `queued`. Send `Idempotency-Key` to make retries safe: a repeat "
    "with the same body returns 200 and the original task.",
    response_model=TaskDetail,
    status_code=201,
    responses={200: {"model": TaskDetail}, **error_responses(400, 401, 409, 413, 422, 503)},
)
async def create_task(
    body: TaskCreateRequest,
    response: Response,
    principal: OperatorPrincipal,
    container: ContainerDep,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)
    ] = None,
) -> TaskDetail:
    view, created = await container.tasks.create(body, principal.scope, idempotency_key)
    response.status_code = 201 if created else 200
    return TaskDetail.from_view(view)


@router.get(
    "/tasks",
    summary="List tasks",
    response_model=Page[TaskSummary],
    responses=error_responses(401, 422, 503),
)
async def list_tasks(
    principal: OperatorPrincipal,
    container: ContainerDep,
    status_filter: Annotated[list[TaskStatus] | None, Query(alias="status")] = None,
    node_id: UUID | None = None,
    name: Annotated[str | None, Query(max_length=128)] = None,
    created_after: UtcDatetime | None = None,
    created_before: UtcDatetime | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: str | None = None,
) -> Page[TaskSummary]:
    page = await container.tasks.list_tasks(
        scope=principal.scope,
        statuses=status_filter,
        node_id=node_id,
        name=name,
        created_after=created_after,
        created_before=created_before,
        cursor=cursor,
        limit=limit,
    )
    return Page(
        items=[TaskSummary.from_model(task) for task in page.items], next_cursor=page.next_cursor
    )


@router.get(
    "/tasks/{id}",
    summary="Get a task",
    response_model=TaskDetail,
    responses=error_responses(401, 404, 422, 503),
)
async def get_task(id: UUID, principal: OperatorPrincipal, container: ContainerDep) -> TaskDetail:
    return TaskDetail.from_view(await container.tasks.get(id, principal.scope))


@router.post(
    "/tasks/{id}/started",
    summary="Report that a task container started",
    response_model=TaskStartedResponse,
    responses=error_responses(400, 401, 403, 404, 409, 422, 503),
)
async def task_started(
    id: UUID, body: TaskStartedRequest, principal: NodeAuth, container: ContainerDep
) -> TaskStartedResponse:
    status = await container.tasks.started(id, principal.node.id, body)
    return TaskStartedResponse(task_id=id, status=status)


@router.post(
    "/tasks/{id}/result",
    summary="Report the final result of a task attempt",
    response_model=TaskResultResponse,
    responses=error_responses(400, 401, 403, 404, 409, 422, 503),
)
async def task_result(
    id: UUID, body: TaskResultRequest, principal: NodeAuth, container: ContainerDep
) -> TaskResultResponse:
    status = await container.tasks.finish(id, principal.node.id, body)
    return TaskResultResponse(task_id=id, status=status)


@router.post(
    "/tasks/{id}/logs",
    summary="Append log entries",
    description="Idempotent per (attempt, seq). Entries beyond the per-task limits are dropped and "
    "`truncated` is returned.",
    response_model=LogBatchResponse,
    responses=error_responses(400, 401, 403, 404, 409, 413, 422, 503),
)
async def post_logs(
    id: UUID, body: LogBatchRequest, principal: NodeAuth, container: ContainerDep
) -> LogBatchResponse:
    outcome = await container.logs.create_logs(id, principal.node.id, body)
    return LogBatchResponse.from_outcome(outcome)


@router.get(
    "/tasks/{id}/logs",
    summary="Read log entries",
    description="Page through entries with `after_seq`; poll with the returned `next_after_seq` to follow a task.",
    response_model=LogPage,
    responses=error_responses(401, 404, 422, 503),
)
async def get_logs(
    id: UUID,
    principal: OperatorPrincipal,
    container: ContainerDep,
    attempt: Annotated[int | None, Query(ge=1)] = None,
    after_seq: Annotated[int, Query(ge=-1, le=2**63 - 1)] = -1,
    limit: Annotated[int, Query(ge=1, le=5000)] = 500,
    min_level: LogLevel = LogLevel.DEBUG,
    stream: LogStream | None = None,
) -> LogPage:
    data = await container.logs.get_logs(
        id,
        principal.scope,
        attempt=attempt,
        after_seq=after_seq,
        limit=limit,
        min_level=min_level,
        stream=stream,
    )
    return LogPage.from_data(data)
