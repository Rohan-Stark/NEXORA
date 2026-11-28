from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query

from nexora_coordinator.api.responses import error_responses
from nexora_coordinator.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from nexora_coordinator.dependencies.auth import ContainerDep, OperatorPrincipal
from nexora_coordinator.schemas.common import Page
from nexora_coordinator.schemas.scheduler import (
    EvaluationResponse,
    ExplanationResponse,
    PlacementHistoryItem,
    SchedulerStatus,
    TaskRequirementRequest,
)
from nexora_coordinator.services.scheduler.enums import PlacementOutcome
from nexora_coordinator.services.scheduler.models import SCHEDULER_VERSION

router = APIRouter(prefix="/scheduler", tags=["scheduler"])


@router.post(
    "/evaluate",
    summary="Evaluate a task requirement against the cluster",
    description="Dry run: filters, scores and selects a node for a hypothetical task and returns every "
    "candidate with its filter decisions and score breakdown. Nothing is assigned or stored.",
    response_model=EvaluationResponse,
    responses=error_responses(400, 401, 422, 503),
)
async def evaluate(
    body: TaskRequirementRequest, principal: OperatorPrincipal, container: ContainerDep
) -> EvaluationResponse:
    result = await container.scheduler.evaluate_candidates(
        body.to_requirement(),
        principal.scope,
        strategy=body.strategy.value if body.strategy else None,
    )
    return EvaluationResponse.from_result(result)


@router.get(
    "/explanations/{task_id}",
    summary="Explain a task's placement",
    description="The latest recorded decision for the task: selected node, scores, per-node filter "
    "decisions and the reasons. 404 `EXPLANATION_NOT_FOUND` until the scheduler has decided.",
    response_model=ExplanationResponse,
    responses=error_responses(401, 404, 422, 503),
)
async def explain(
    task_id: UUID, principal: OperatorPrincipal, container: ContainerDep
) -> ExplanationResponse:
    stored = await container.scheduler.explain_placement(task_id, principal.scope)
    return ExplanationResponse.from_stored(stored)


@router.get(
    "/history",
    summary="Placement history",
    description="Scheduling decisions, newest first, optionally filtered by task, node or outcome.",
    response_model=Page[PlacementHistoryItem],
    responses=error_responses(401, 422, 503),
)
async def history(
    principal: OperatorPrincipal,
    container: ContainerDep,
    task_id: UUID | None = None,
    node_id: UUID | None = None,
    outcome: PlacementOutcome | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    cursor: str | None = None,
) -> Page[PlacementHistoryItem]:
    page = await container.scheduler.list_history(
        scope=principal.scope,
        task_id=task_id,
        node_id=node_id,
        outcome=outcome,
        cursor=cursor,
        limit=limit,
    )
    return Page(
        items=[PlacementHistoryItem.from_stored(item) for item in page.items],
        next_cursor=page.next_cursor,
    )


@router.get(
    "/status",
    summary="Scheduler status",
    description="Configuration, whether the scheduling loop is running in this process and the outcome of "
    "the last cycle. `last_cycle_at` is null until a cycle has run.",
    response_model=SchedulerStatus,
    responses=error_responses(401, 503),
)
async def scheduler_status(
    principal: OperatorPrincipal, container: ContainerDep
) -> SchedulerStatus:
    scheduler = container.scheduler
    settings = container.settings
    last = scheduler.last_cycle
    return SchedulerStatus.model_validate(
        {
            "enabled": settings.scheduler_enabled,
            "loop_running": scheduler.loop_running,
            "version": SCHEDULER_VERSION,
            "strategy": scheduler.policy.strategy.value,
            "interval_seconds": settings.scheduler_interval_seconds,
            "failover_enabled": settings.failover_enabled,
            "require_container_runtime": scheduler.policy.require_container_runtime,
            "weights": scheduler.policy.weights.normalized(),
            "last_cycle_at": scheduler.last_cycle_at,
            "last_cycle": None
            if last is None
            else {
                "considered": last.considered,
                "placed": last.placed,
                "unschedulable": last.unschedulable,
                "conflicts": last.conflicts,
                "failovers": last.failovers,
                "skipped": last.skipped,
                "duration_seconds": round(last.duration_seconds, 4),
            },
        }
    )


@router.get(
    "/metrics",
    summary="Scheduler metrics",
    description="Counters and timings: `scheduler_requests_total`, `scheduler_success_total`, "
    "`scheduler_failure_total`, `node_filter_count`, `placement_duration`, `reschedule_count` and "
    "`candidate_count`.",
    responses=error_responses(401, 503),
)
async def metrics(principal: OperatorPrincipal, container: ContainerDep) -> dict[str, Any]:
    return container.scheduler.metrics.snapshot()
