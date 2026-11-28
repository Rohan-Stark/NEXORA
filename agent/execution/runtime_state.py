"""Lifecycle states of one container execution and the transitions between them."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from nexora_agent.exceptions import StateTransitionError


class ContainerState(StrEnum):
    CREATED = "created"
    PULLING_IMAGE = "pulling_image"
    STARTING = "starting"
    RUNNING = "running"
    EXITED = "exited"  # the process ended on its own, with any exit code
    FAILED = "failed"  # the platform failed: pull, start, daemon or node
    STOPPED = "stopped"  # the agent stopped it: timeout, stop order, watchdog
    CLEANING = "cleaning"
    COMPLETED = "completed"  # cleanup finished; says nothing about the task's own outcome


_ALLOWED: dict[ContainerState, frozenset[ContainerState]] = {
    ContainerState.CREATED: frozenset(
        {ContainerState.PULLING_IMAGE, ContainerState.STARTING, ContainerState.FAILED}
    ),
    ContainerState.PULLING_IMAGE: frozenset({ContainerState.STARTING, ContainerState.FAILED}),
    ContainerState.STARTING: frozenset({ContainerState.RUNNING, ContainerState.FAILED}),
    ContainerState.RUNNING: frozenset(
        {ContainerState.EXITED, ContainerState.STOPPED, ContainerState.FAILED}
    ),
    ContainerState.EXITED: frozenset({ContainerState.CLEANING}),
    ContainerState.FAILED: frozenset({ContainerState.CLEANING}),
    ContainerState.STOPPED: frozenset({ContainerState.CLEANING}),
    ContainerState.CLEANING: frozenset({ContainerState.COMPLETED}),
    ContainerState.COMPLETED: frozenset(),
}

FINISHED_STATES = frozenset({ContainerState.EXITED, ContainerState.FAILED, ContainerState.STOPPED})


@dataclass(frozen=True, slots=True)
class StateChange:
    source: ContainerState | None
    target: ContainerState
    at: datetime
    detail: str = ""


class ExecutionStateMachine:
    """Validated lifecycle tracking; a listener sees every change after it was applied."""

    def __init__(
        self,
        listener: Callable[[StateChange], None] | None = None,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._state = ContainerState.CREATED
        self._listener = listener
        self._clock = clock
        self.history: list[StateChange] = [StateChange(None, ContainerState.CREATED, clock())]

    @property
    def state(self) -> ContainerState:
        return self._state

    @property
    def finished(self) -> bool:
        return self._state in FINISHED_STATES or self._state in (
            ContainerState.CLEANING,
            ContainerState.COMPLETED,
        )

    def can_transition(self, target: ContainerState) -> bool:
        return target in _ALLOWED[self._state]

    def transition(self, target: ContainerState, detail: str = "") -> StateChange:
        if not self.can_transition(target):
            raise StateTransitionError(
                f"illegal container transition {self._state.value} -> {target.value}",
                source=self._state.value,
                target=target.value,
            )
        change = StateChange(self._state, target, self._clock(), detail)
        self._state = target
        self.history.append(change)
        if self._listener is not None:
            self._listener(change)
        return change

    def timeline(self) -> list[dict[str, str]]:
        return [
            {"state": change.target.value, "at": change.at.isoformat()}
            | ({"detail": change.detail} if change.detail else {})
            for change in self.history
        ]
