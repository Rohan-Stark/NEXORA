import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from support import task_payload

from nexora_coordinator.core.exceptions import ValidationFailed
from nexora_coordinator.core.pagination import decode_cursor, encode_cursor
from nexora_coordinator.core.security import (
    NODE_TOKEN_PREFIX,
    generate_node_token,
    hash_token,
    tokens_equal,
)
from nexora_coordinator.database.types import EnumText, in_values
from nexora_coordinator.domain.enums import LogLevel, NodeStatus, OsType, levels_at_or_above
from nexora_coordinator.domain.placement import PlacementCandidate, PlacementDecision
from nexora_coordinator.events.bus import EventPublisher
from nexora_coordinator.events.types import (
    DomainEvent,
    NodeRegistered,
    TaskTransitioned,
)
from nexora_coordinator.schemas.tasks import TaskCreateRequest
from nexora_coordinator.services.heartbeat_service import should_persist
from nexora_coordinator.services.log_service import TRUNCATION_MARKER, truncate_message
from nexora_coordinator.services.task_service import request_fingerprint

pytestmark = pytest.mark.unit

NOW = datetime(2026, 11, 27, 12, 0, 0, tzinfo=UTC)


def test_cursor_round_trip() -> None:
    item = uuid4()
    cursor = encode_cursor(NOW, item, "cursor-test")
    assert "=" not in cursor
    assert decode_cursor(cursor, "cursor-test") == (NOW, item)
    with pytest.raises(ValidationFailed):
        decode_cursor(cursor, "another-key")


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-cursor",
        "",
        base64.urlsafe_b64encode(b"[]").decode(),
        base64.urlsafe_b64encode(
            json.dumps({"t": "2026-01-01T00:00:00", "i": str(uuid4())}).encode()
        ).decode(),
        base64.urlsafe_b64encode(
            json.dumps({"t": "2026-01-01T00:00:00+00:00", "i": "nope"}).encode()
        ).decode(),
    ],
)
def test_invalid_cursors_are_validation_errors(bad: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        decode_cursor(bad, "cursor-test")
    assert raised.value.details == [{"field": "cursor", "problem": "is not a valid cursor"}]


def test_node_tokens_are_unique_prefixed_and_high_entropy() -> None:
    first, second = generate_node_token(), generate_node_token()
    assert first != second
    assert first.startswith(NODE_TOKEN_PREFIX)
    assert len(first) >= 40


def test_token_lookup_uses_the_contract_digest() -> None:
    token = generate_node_token()
    assert hash_token(token) == hashlib.sha256(token.encode()).hexdigest()


def test_token_comparison() -> None:
    assert tokens_equal("abc", "abc")
    assert not tokens_equal("abc", "abd")
    assert not tokens_equal("abc", "")


def test_short_messages_are_unchanged() -> None:
    assert truncate_message("hello", 100) == "hello"


def test_long_messages_are_cut_to_the_byte_limit_with_a_marker() -> None:
    result = truncate_message("a" * 20_000, 8192)
    assert len(result.encode()) == 8192
    assert result.endswith(TRUNCATION_MARKER)


def test_truncation_never_splits_a_multibyte_character() -> None:
    result = truncate_message("é" * 9000, 8192)
    assert len(result.encode()) <= 8192
    result.encode().decode()  # raises if a character was split
    assert result.endswith(TRUNCATION_MARKER)


@pytest.mark.parametrize(
    ("persisted_ago", "docker_changed", "offline", "expected"),
    [
        (None, False, False, True),
        (10, False, False, False),
        (29.9, False, False, False),
        (30, False, False, True),
        (31, False, False, True),
        (5, True, False, True),
        (5, False, True, True),
    ],
)
def test_heartbeat_persistence_decision(
    persisted_ago: float | None, docker_changed: bool, offline: bool, expected: bool
) -> None:
    persisted_at = None if persisted_ago is None else NOW - timedelta(seconds=persisted_ago)
    assert (
        should_persist(
            now=NOW,
            persisted_at=persisted_at,
            interval_seconds=30,
            docker_changed=docker_changed,
            node_offline=offline,
        )
        is expected
    )


def test_log_levels_at_or_above() -> None:
    assert levels_at_or_above(LogLevel.DEBUG) == list(LogLevel)
    assert levels_at_or_above(LogLevel.WARNING) == [LogLevel.WARNING, LogLevel.ERROR]
    assert levels_at_or_above(LogLevel.ERROR) == [LogLevel.ERROR]


def test_request_fingerprint_ignores_key_order_and_explicit_defaults() -> None:
    explicit = TaskCreateRequest.model_validate(
        {
            "name": "t",
            "image": "alpine",
            "timeout_seconds": 3600,
            "max_attempts": 1,
            "required_resources": {"memory_mib": 512, "cpu_cores": 1.0},
        }
    )
    implicit = TaskCreateRequest.model_validate({"image": "alpine", "name": "t"})
    assert request_fingerprint(explicit) == request_fingerprint(implicit)
    other = TaskCreateRequest.model_validate(task_payload())
    assert request_fingerprint(other) != request_fingerprint(implicit)


def test_placement_decision_json_caps_candidates_and_stringifies_ids() -> None:
    node_id = uuid4()
    candidates = tuple(
        PlacementCandidate(uuid4(), f"h{i}", False, None, ("insufficient_cpu",)) for i in range(80)
    )
    decision = PlacementDecision(
        "unschedulable",
        "spread",
        "unschedulable: insufficient_cpu on 80 nodes",
        None,
        None,
        candidates,
    )
    data = decision.as_json()
    assert len(data["candidates"]) == 50
    assert data["node_id"] is None
    assert data["candidates"][0]["rejections"] == ["insufficient_cpu"]
    placed = PlacementDecision("placed", "pack", "ok", node_id, 12.5)
    assert placed.as_json()["node_id"] == str(node_id)
    json.dumps(placed.as_json())


def test_event_payloads_are_json_friendly() -> None:
    node_id = uuid4()
    event = NodeRegistered(node_id, "host", "linux")
    assert event.name == "node.registered"
    assert event.payload() == {"node_id": str(node_id), "hostname": "host", "os_type": "linux"}
    transition = TaskTransitioned(node_id, "queued", "assigned", 1, "placed")
    assert transition.payload()["node_id"] is None


async def test_publisher_delivers_by_type_and_to_global_subscribers() -> None:
    seen: list[str] = []
    publisher = EventPublisher()

    async def only_registered(event: DomainEvent) -> None:
        seen.append("typed:" + event.name)

    async def everything(event: DomainEvent) -> None:
        seen.append("all:" + event.name)

    publisher.subscribe(NodeRegistered, only_registered)
    publisher.subscribe_all(everything)
    await publisher.publish(
        [
            NodeRegistered(uuid4(), "h", "linux"),
            TaskTransitioned(uuid4(), None, "created", 0, "submitted"),
        ]
    )
    assert seen == [
        "all:node.registered",
        "typed:node.registered",
        "all:task.transitioned",
    ]


async def test_a_failing_handler_does_not_stop_other_handlers() -> None:
    seen: list[str] = []
    publisher = EventPublisher()

    async def broken(event: DomainEvent) -> None:
        raise RuntimeError("handler bug")

    async def healthy(event: DomainEvent) -> None:
        seen.append(event.name)

    publisher.subscribe_all(broken)
    publisher.subscribe_all(healthy)
    await publisher.publish([NodeRegistered(uuid4(), "h", "linux")])
    assert seen == ["node.registered"]


def test_enum_text_type_binds_values_and_parses_results() -> None:
    column_type = EnumText(NodeStatus)
    assert column_type.process_bind_param(NodeStatus.BUSY, None) == "busy"  # type: ignore[arg-type]
    assert column_type.process_bind_param("offline", None) == "offline"  # type: ignore[arg-type]
    assert column_type.process_bind_param(None, None) is None  # type: ignore[arg-type]
    assert column_type.process_result_value("online", None) is NodeStatus.ONLINE  # type: ignore[arg-type]
    assert column_type.process_result_value(None, None) is None  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="not a valid NodeStatus"):
        column_type.process_bind_param("sleeping", None)  # type: ignore[arg-type]


def test_check_constraint_value_list_is_generated_from_the_enum() -> None:
    assert in_values("os_type", OsType) == "os_type IN ('windows', 'linux', 'macos')"
