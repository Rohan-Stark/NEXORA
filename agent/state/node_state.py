from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from nexora_agent.exceptions import StateTransitionError


class NodeRuntimeState(StrEnum):
    INITIALIZING = "initializing"
    REGISTERING = "registering"
    ONLINE = "online"
    IDLE = "idle"
    BUSY = "busy"
    OFFLINE = "offline"
    ERROR = "error"


S = NodeRuntimeState

STATE_MEANINGS: dict[NodeRuntimeState, str] = {
    S.INITIALIZING: "The process is starting: settings, logging and local state are being loaded.",
    S.REGISTERING: "Hardware is discovered and the node is being registered with the coordinator.",
    S.ONLINE: "Registered and in contact with the coordinator; the runtime has not settled yet.",
    S.IDLE: "The runtime is up and no task is running.",
    S.BUSY: "At least one task is running.",
    S.OFFLINE: "The coordinator is unreachable (or the agent is shutting down). Running tasks continue.",
    S.ERROR: "A fatal condition stopped the agent from operating; recovery needs a re-registration.",
}

# (from, to) -> what causes it. This table is the single source of truth: legality is derived from it
# and the generated documentation (`render_transition_docs`) is rendered from it.
TRANSITIONS: dict[tuple[NodeRuntimeState, NodeRuntimeState], str] = {
    (S.INITIALIZING, S.REGISTERING): "Hardware discovered; registration begins.",
    (S.INITIALIZING, S.OFFLINE): "Shutdown requested before registration started.",
    (S.INITIALIZING, S.ERROR): "Startup failed (configuration, local state or discovery).",
    (S.REGISTERING, S.ONLINE): "The coordinator accepted the registration.",
    (
        S.REGISTERING,
        S.OFFLINE,
    ): "The coordinator is unavailable; registration is retried with backoff.",
    (
        S.REGISTERING,
        S.ERROR,
    ): "Registration was rejected permanently (invalid join token or payload).",
    (S.ONLINE, S.IDLE): "The runtime started and no task is running.",
    (S.ONLINE, S.BUSY): "Tasks were already running when contact was (re)established.",
    (S.ONLINE, S.OFFLINE): "Consecutive heartbeats failed, or shutdown began.",
    (S.ONLINE, S.REGISTERING): "The coordinator rejected the node credentials; re-registering.",
    (S.ONLINE, S.ERROR): "A fatal runtime error occurred.",
    (S.IDLE, S.BUSY): "A task started.",
    (S.IDLE, S.OFFLINE): "Consecutive heartbeats failed, or shutdown began.",
    (S.IDLE, S.REGISTERING): "The coordinator rejected the node credentials; re-registering.",
    (S.IDLE, S.ERROR): "A fatal runtime error occurred.",
    (S.BUSY, S.IDLE): "The last running task finished.",
    (S.BUSY, S.OFFLINE): "Consecutive heartbeats failed, or shutdown began; tasks keep running.",
    (S.BUSY, S.REGISTERING): "The coordinator rejected the node credentials; re-registering.",
    (S.BUSY, S.ERROR): "A fatal runtime error occurred.",
    (S.OFFLINE, S.REGISTERING): "Registration is retried after a failure.",
    (S.OFFLINE, S.ONLINE): "A heartbeat succeeded again.",
    (S.OFFLINE, S.ERROR): "A fatal runtime error occurred while offline.",
    (S.ERROR, S.REGISTERING): "Supervised recovery: registration is attempted again.",
    (S.ERROR, S.OFFLINE): "Shutdown after a fatal error.",
}

ALLOWED: dict[NodeRuntimeState, frozenset[NodeRuntimeState]] = {
    state: frozenset(target for (source, target) in TRANSITIONS if source is state)
    for state in NodeRuntimeState
}

Listener = Callable[["StateTransition"], None]


@dataclass(frozen=True, slots=True)
class StateTransition:
    source: NodeRuntimeState
    target: NodeRuntimeState
    reason: str
    at: datetime


class NodeStateMachine:
    """Holds the runtime state of the node and refuses every transition not in `TRANSITIONS`."""

    def __init__(
        self,
        initial: NodeRuntimeState = NodeRuntimeState.INITIALIZING,
        *,
        history_limit: int = 50,
    ) -> None:
        self._state = initial
        self._history: deque[StateTransition] = deque(maxlen=history_limit)
        self._listeners: list[Listener] = []

    @property
    def state(self) -> NodeRuntimeState:
        return self._state

    @property
    def history(self) -> list[StateTransition]:
        return list(self._history)

    def add_listener(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def can_transition(self, target: NodeRuntimeState) -> bool:
        return target in ALLOWED[self._state]

    def transition(self, target: NodeRuntimeState, reason: str) -> StateTransition:
        if not self.can_transition(target):
            raise StateTransitionError(
                f"illegal transition {self._state.value} -> {target.value}",
                source=self._state.value,
                target=target.value,
                reason=reason,
            )
        change = StateTransition(self._state, target, reason, datetime.now(UTC))
        self._state = target
        self._history.append(change)
        for listener in self._listeners:
            listener(change)
        return change

    def ensure(self, target: NodeRuntimeState, reason: str) -> bool:
        """Move to `target` unless already there; returns whether a transition happened."""
        if self._state is target:
            return False
        self.transition(target, reason)
        return True


def render_transition_docs() -> str:
    """Markdown and Mermaid documentation generated from the transition table."""
    lines = [
        "# Agent runtime state machine",
        "",
        "<!-- Generated by `nexora-agent --print-state-docs`; do not edit by hand. -->",
        "",
        "The node runtime state is separate from the coordinator's node status (`online`, `busy`,",
        "`offline`, DM-0015). It describes what this agent is doing; the coordinator derives its own view",
        "from heartbeats and task reports.",
        "",
        "## States",
        "",
        "| State | Meaning |",
        "|-------|---------|",
    ]
    lines += [f"| `{state.value}` | {STATE_MEANINGS[state]} |" for state in NodeRuntimeState]
    lines += ["", "## Legal transitions", "", "| From | To | Cause |", "|------|----|-------|"]
    lines += [
        f"| `{source.value}` | `{target.value}` | {cause} |"
        for (source, target), cause in TRANSITIONS.items()
    ]
    lines += [
        "",
        "Any transition not listed above is rejected with `illegal_state_transition`.",
        "",
    ]
    lines += [
        "## Diagram",
        "",
        "```mermaid",
        "stateDiagram-v2",
        f"    [*] --> {S.INITIALIZING.value}",
    ]
    lines += [f"    {source.value} --> {target.value}" for (source, target) in TRANSITIONS]
    lines += ["```", ""]
    return "\n".join(lines)
