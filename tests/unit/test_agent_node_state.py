from pathlib import Path

import pytest

from nexora_agent.exceptions import StateTransitionError
from nexora_agent.state.node_state import (
    ALLOWED,
    STATE_MEANINGS,
    TRANSITIONS,
    NodeRuntimeState,
    NodeStateMachine,
    render_transition_docs,
)

pytestmark = pytest.mark.unit

S = NodeRuntimeState
DOCS = Path(__file__).resolve().parents[2] / "docs" / "architecture" / "agent-state-machine.md"


def test_every_state_is_documented_and_has_an_exit() -> None:
    assert set(STATE_MEANINGS) == set(NodeRuntimeState)
    assert all(ALLOWED[state] for state in NodeRuntimeState)


def test_happy_path_walks_every_stage() -> None:
    machine = NodeStateMachine()
    for target in (S.REGISTERING, S.ONLINE, S.IDLE, S.BUSY, S.IDLE, S.OFFLINE, S.ONLINE, S.BUSY):
        machine.transition(target, "test")
    assert machine.state is S.BUSY
    assert [change.target for change in machine.history][-1] is S.BUSY


@pytest.mark.parametrize(
    ("source", "target"),
    [
        (source, target)
        for source in NodeRuntimeState
        for target in NodeRuntimeState
        if (source, target) not in TRANSITIONS
    ],
)
def test_every_unlisted_transition_is_rejected(source: S, target: S) -> None:
    machine = NodeStateMachine(source)
    assert not machine.can_transition(target)
    with pytest.raises(StateTransitionError) as caught:
        machine.transition(target, "forbidden")
    assert caught.value.context["source"] == source.value
    assert machine.state is source


@pytest.mark.parametrize(("source", "target"), list(TRANSITIONS))
def test_every_listed_transition_is_accepted(source: S, target: S) -> None:
    machine = NodeStateMachine(source)
    change = machine.transition(target, "listed")
    assert (change.source, change.target) == (source, target)


def test_ensure_is_a_noop_when_already_in_state() -> None:
    machine = NodeStateMachine(S.IDLE)
    assert machine.ensure(S.IDLE, "same") is False
    assert machine.ensure(S.BUSY, "work") is True
    assert machine.history[-1].reason == "work"


def test_listeners_see_transitions_and_history_is_bounded() -> None:
    machine = NodeStateMachine(S.IDLE, history_limit=3)
    seen: list[S] = []
    machine.add_listener(lambda change: seen.append(change.target))
    for _ in range(4):
        machine.transition(S.BUSY, "a")
        machine.transition(S.IDLE, "b")
    assert len(seen) == 8
    assert len(machine.history) == 3


def test_error_is_recoverable_only_through_registration_or_shutdown() -> None:
    assert ALLOWED[S.ERROR] == {S.REGISTERING, S.OFFLINE}


def test_committed_state_documentation_matches_the_generator() -> None:
    assert DOCS.read_text(encoding="utf-8").replace("\r\n", "\n") == render_transition_docs()


def test_generated_documentation_lists_every_transition() -> None:
    text = render_transition_docs()
    assert text.count("| `") >= len(TRANSITIONS) + len(STATE_MEANINGS)
    assert "stateDiagram-v2" in text
    assert "illegal_state_transition" in text
