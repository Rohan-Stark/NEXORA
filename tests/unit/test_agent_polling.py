from uuid import uuid4

import pytest
from agent_support import assignment

from nexora_agent.communication.models import AssignmentWire, HeartbeatResponse, StopOrder
from nexora_agent.exceptions import TaskValidationFailure
from nexora_agent.services.polling import TaskPollingService, to_task_spec

pytestmark = pytest.mark.unit


def wire(**overrides: object) -> AssignmentWire:
    return AssignmentWire.model_validate({**assignment(["python", "-c", "print(1)"]), **overrides})


class Recorder:
    def __init__(self) -> None:
        self.dispatched: list[list[object]] = []
        self.rejected: list[tuple[AssignmentWire, TaskValidationFailure]] = []
        self.stopped: list[list[StopOrder]] = []
        self.order: list[str] = []

    async def dispatch(self, specs: list[object]) -> None:  # type: ignore[override]
        self.order.append("dispatch")
        self.dispatched.append(specs)

    async def reject(self, assignment: AssignmentWire, error: TaskValidationFailure) -> None:
        self.order.append("reject")
        self.rejected.append((assignment, error))

    async def stop_tasks(self, orders: list[StopOrder]) -> None:
        self.order.append("stop")
        self.stopped.append(orders)


def response(
    assignments: list[AssignmentWire] | None = None, stops: list[StopOrder] | None = None
) -> HeartbeatResponse:
    return HeartbeatResponse.model_validate(
        {
            "server_time": "2026-11-28T00:00:00Z",
            "node_status": "online",
            "heartbeat_interval_seconds": 5,
            "assignments": [a.model_dump(mode="json") for a in assignments or []],
            "stop_tasks": [s.model_dump(mode="json") for s in stops or []],
        }
    )


def test_a_valid_assignment_becomes_a_runtime_spec() -> None:
    work = wire(environment={"MODE": "fast"}, timeout_seconds=90, attempt=2)
    spec = to_task_spec(work)
    assert spec.task_id == work.task_id
    assert spec.attempt == 2
    assert spec.command == ("python", "-c", "print(1)")
    assert spec.environment == {"MODE": "fast"}
    assert spec.timeout_seconds == 90
    assert spec.key == (work.task_id, 2)


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"command": None}, "command"),
        ({"command": []}, "command"),
        ({"command": ["ok", ""]}, "command"),
        ({"command": ["bad\x00nul"]}, "command"),
        ({"command": ["x" * 5000]}, "command"),
        ({"attempt": 0}, "attempt"),
        ({"name": "   "}, "name"),
        ({"timeout_seconds": 0}, "timeout_seconds"),
        ({"timeout_seconds": 90_000}, "timeout_seconds"),
        ({"environment": {"1BAD": "x"}}, "environment"),
        ({"environment": {"OK": "nul\x00"}}, "environment"),
    ],
)
def test_invalid_assignments_are_rejected_with_the_field_named(
    override: dict[str, object], field: str
) -> None:
    with pytest.raises(TaskValidationFailure) as caught:
        to_task_spec(wire(**override))
    assert caught.value.context["field"] == field
    assert caught.value.context["attempt"] >= 0
    assert not caught.value.retryable


async def test_inactive_service_ignores_everything() -> None:
    recorder = Recorder()
    service = TaskPollingService(recorder)  # type: ignore[arg-type]
    await service.handle_response(
        response([wire()], [StopOrder(task_id=uuid4(), attempt=1, reason="x")])
    )
    assert recorder.order == []
    assert not service.active


async def test_valid_assignments_are_dispatched_and_invalid_ones_rejected() -> None:
    recorder = Recorder()
    service = TaskPollingService(recorder)  # type: ignore[arg-type]
    service.start()
    good, bad = wire(), wire(command=None)
    await service.handle_response(response([good, bad]))
    assert len(recorder.dispatched) == 1
    assert [spec.task_id for spec in recorder.dispatched[0]] == [good.task_id]  # type: ignore[attr-defined]
    assert [a.task_id for a, _ in recorder.rejected] == [bad.task_id]
    assert recorder.rejected[0][1].context["field"] == "command"


async def test_stop_orders_are_handled_before_new_work() -> None:
    recorder = Recorder()
    service = TaskPollingService(recorder)  # type: ignore[arg-type]
    service.start()
    stop = StopOrder(task_id=uuid4(), attempt=1, reason="stale_attempt")
    await service.handle_response(response([wire()], [stop]))
    assert recorder.order == ["stop", "dispatch"]
    assert recorder.stopped == [[stop]]


async def test_an_empty_response_does_nothing_and_stopping_deactivates() -> None:
    recorder = Recorder()
    service = TaskPollingService(recorder)  # type: ignore[arg-type]
    service.start()
    await service.handle_response(response())
    assert recorder.order == []
    service.stop()
    await service.handle_response(response([wire()]))
    assert recorder.order == []
