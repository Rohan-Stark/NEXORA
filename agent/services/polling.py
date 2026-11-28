import re
from typing import Protocol

from nexora_agent.communication.models import AssignmentWire, HeartbeatResponse, StopOrder
from nexora_agent.exceptions import TaskValidationFailure
from nexora_agent.logging.logger import get_logger
from nexora_agent.runtime.task import TaskSpec

_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_TIMEOUT_SECONDS = 86_400
_log = get_logger(__name__)


class TaskDispatcher(Protocol):
    """The runtime side of task delivery."""

    async def dispatch(self, specs: list[TaskSpec]) -> None: ...

    async def reject(self, assignment: AssignmentWire, error: TaskValidationFailure) -> None: ...

    async def stop_tasks(self, orders: list[StopOrder]) -> None: ...


def to_task_spec(assignment: AssignmentWire, *, require_command: bool = True) -> TaskSpec:
    """Validate an assignment and convert it to the runtime DTO.

    The container engine can run an image's default command, so it passes `require_command=False`.
    """

    def invalid(field_name: str, problem: str) -> TaskValidationFailure:
        return TaskValidationFailure(
            f"assignment is invalid: {field_name} {problem}",
            task_id=str(assignment.task_id),
            attempt=assignment.attempt,
            field=field_name,
        )

    if assignment.attempt < 1:
        raise invalid("attempt", "must be at least 1")
    if not assignment.name.strip():
        raise invalid("name", "must not be empty")
    if require_command and not assignment.command:
        raise invalid(
            "command", "is required: the local engine cannot run an image's default command"
        )
    for item in assignment.command or []:
        if not item or "\x00" in item or len(item.encode()) > 4096:
            raise invalid("command", "items must be 1 to 4096 bytes without NUL characters")
    if not 1 <= assignment.timeout_seconds <= MAX_TIMEOUT_SECONDS:
        raise invalid("timeout_seconds", f"must be between 1 and {MAX_TIMEOUT_SECONDS}")
    for key, value in assignment.environment.items():
        if not _ENV_KEY.fullmatch(key) or "\x00" in value:
            raise invalid("environment", f"has an invalid entry '{key[:32]}'")
    return TaskSpec(
        task_id=assignment.task_id,
        attempt=assignment.attempt,
        name=assignment.name,
        image=assignment.image,
        command=tuple(assignment.command or ()),
        timeout_seconds=assignment.timeout_seconds,
        environment=dict(assignment.environment),
        cpu_cores=assignment.required_resources.cpu_cores,
        memory_mib=assignment.required_resources.memory_mib,
        gpu=assignment.required_resources.gpu,
    )


class TaskPollingService:
    """Turns each heartbeat response into runtime work: validate, convert, dispatch.

    DM-0013: the coordinator has no task-poll endpoint; assignments and stop orders are returned by the
    heartbeat, so the heartbeat cadence is the polling cadence and `HeartbeatService.poll_now` polls early.
    """

    def __init__(self, dispatcher: TaskDispatcher, *, require_command: bool = True) -> None:
        self._dispatcher = dispatcher
        self._require_command = require_command
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> None:
        self._active = True

    def stop(self) -> None:
        self._active = False

    async def handle_response(self, response: HeartbeatResponse) -> None:
        if not self._active:
            return
        if response.stop_tasks:
            await self._dispatcher.stop_tasks(list(response.stop_tasks))
        specs: list[TaskSpec] = []
        for assignment in response.assignments:
            try:
                specs.append(to_task_spec(assignment, require_command=self._require_command))
            except TaskValidationFailure as failure:
                _log.error("task.invalid", **failure.context, message=failure.message)
                await self._dispatcher.reject(assignment, failure)
        if specs:
            await self._dispatcher.dispatch(specs)
