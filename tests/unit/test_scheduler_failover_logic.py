import pytest
from pydantic import ValidationError
from scheduler_support import POLICY, request, snapshot
from support import make_settings

from nexora_coordinator.core.config import Settings
from nexora_coordinator.domain.enums import NodeStatus, TaskStatus
from nexora_coordinator.services.scheduler.enums import FailoverCause, PlacementStrategy
from nexora_coordinator.services.scheduler.failover_manager import (
    FailoverThresholds,
    classify_node,
    failover_decision,
)
from nexora_coordinator.services.scheduler.metrics import SchedulerMetrics
from nexora_coordinator.services.scheduler.models import SchedulingPolicy
from nexora_coordinator.services.scheduler.placement_engine import DefaultPlacementEngine

pytestmark = pytest.mark.unit

T = FailoverThresholds(
    heartbeat_timeout_seconds=40.0, running_grace_seconds=120.0, require_container_runtime=False
)


# -- failover classification --------------------------------------------------------------


def test_a_healthy_node_has_no_failover_cause() -> None:
    assert classify_node(NodeStatus.ONLINE, 5.0, True, T) is None
    assert classify_node(NodeStatus.BUSY, None, True, T) is None


def test_offline_is_the_first_cause() -> None:
    assert classify_node(NodeStatus.OFFLINE, 1.0, True, T) is FailoverCause.NODE_OFFLINE


def test_the_heartbeat_timeout_is_strictly_greater_than() -> None:
    assert classify_node(NodeStatus.ONLINE, 40.0, True, T) is None
    assert classify_node(NodeStatus.ONLINE, 40.1, True, T) is FailoverCause.HEARTBEAT_TIMEOUT


def test_a_missing_container_runtime_is_a_cause_only_when_required() -> None:
    assert classify_node(NodeStatus.ONLINE, 1.0, False, T) is None
    strict = FailoverThresholds(40.0, 120.0, True)
    assert classify_node(NodeStatus.ONLINE, 1.0, False, strict) is FailoverCause.NODE_UNHEALTHY


def test_an_assigned_task_moves_immediately_for_any_cause() -> None:
    for cause in FailoverCause:
        assert failover_decision(TaskStatus.ASSIGNED, cause, 1.0, T) == (True, False)


def test_a_running_task_waits_for_the_grace_period_of_silence() -> None:
    assert failover_decision(TaskStatus.RUNNING, FailoverCause.HEARTBEAT_TIMEOUT, 119.0, T) == (
        False,
        True,
    )
    assert failover_decision(TaskStatus.RUNNING, FailoverCause.HEARTBEAT_TIMEOUT, 120.0, T) == (
        True,
        True,
    )
    assert failover_decision(TaskStatus.RUNNING, FailoverCause.NODE_OFFLINE, None, T) == (
        True,
        True,
    )


def test_a_running_task_is_not_moved_for_causes_that_are_not_silence() -> None:
    assert failover_decision(TaskStatus.RUNNING, FailoverCause.NODE_UNHEALTHY, 500.0, T) == (
        False,
        False,
    )


def test_other_task_states_never_move() -> None:
    for status in (TaskStatus.QUEUED, TaskStatus.SUCCESS, TaskStatus.FAILED):
        assert failover_decision(status, FailoverCause.NODE_OFFLINE, 999.0, T) == (False, False)


# -- configuration -----------------------------------------------------------------------


def settings(**overrides: object) -> Settings:
    return make_settings(
        "postgresql+asyncpg://u:p@localhost/db", "redis://localhost:6379/0", "t:", **overrides
    )


def test_thresholds_and_policy_are_built_from_settings() -> None:
    config = settings(
        failover_heartbeat_timeout_seconds=60,
        failover_running_grace_seconds=30,
        scheduler_strategy="pack",
        scheduler_weight_cpu=1.0,
        scheduler_require_container_runtime=True,
    )
    thresholds = FailoverThresholds.from_settings(config)
    policy = SchedulingPolicy.from_settings(config)
    assert thresholds == FailoverThresholds(60.0, 30.0, True)
    assert policy.strategy is PlacementStrategy.PACK
    assert policy.heartbeat_stale_seconds == 60.0
    assert policy.weights.cpu == 1.0
    assert policy.require_container_runtime


def test_defaults_match_the_documented_weights() -> None:
    policy = SchedulingPolicy.from_settings(settings())
    assert policy.weights.as_dict() == {
        "cpu": 0.30, "ram": 0.30, "gpu": 0.25, "health": 0.10, "failures": 0.05
    }  # fmt: skip
    assert policy.strategy is PlacementStrategy.SPREAD
    assert policy.allocatable_fraction == 0.9


def test_settings_reject_all_zero_weights() -> None:
    with pytest.raises(ValidationError, match="scheduler_weight"):
        settings(
            scheduler_weight_cpu=0, scheduler_weight_ram=0, scheduler_weight_gpu=0,
            scheduler_weight_health=0, scheduler_weight_failures=0,
        )  # fmt: skip


def test_settings_reject_an_unknown_strategy_and_bad_ranges() -> None:
    with pytest.raises(ValidationError):
        settings(scheduler_strategy="random")
    with pytest.raises(ValidationError):
        settings(scheduler_allocatable_fraction=1.5)
    with pytest.raises(ValidationError):
        settings(scheduler_weight_cpu=-0.1)


# -- metrics -----------------------------------------------------------------------------


def test_metrics_count_requests_decisions_and_reschedules() -> None:
    metrics = SchedulerMetrics()
    engine = DefaultPlacementEngine()
    placed = engine.decide(
        request(), [snapshot("a"), snapshot("b", status=NodeStatus.OFFLINE)], POLICY
    )
    refused = engine.decide(request(cpu_cores=64), [snapshot("a")], POLICY)
    metrics.record_request("schedule")
    metrics.record_request("schedule")
    metrics.record_decision(placed, success=True)
    metrics.record_decision(refused, success=False)
    metrics.record_reschedule()
    data = metrics.snapshot()
    assert data["scheduler_requests_total"]["total"] == 2
    assert data["scheduler_success_total"] == 1
    assert data["scheduler_failure_total"] == 1
    assert data["reschedule_count"] == 1
    assert data["node_filter_count"]["total"] >= 1
    assert data["candidate_count"]
    assert data["placement_duration"]["count"] == 2
    assert data["placement_duration"]["p95_seconds"] >= 0


def test_an_empty_metrics_snapshot_is_all_zero() -> None:
    data = SchedulerMetrics().snapshot()
    assert data["scheduler_requests_total"]["total"] == 0
    assert data["placement_duration"]["count"] == 0


def test_the_container_runtime_is_required_by_default_now_that_execution_is_docker() -> None:
    assert Settings.model_fields["scheduler_require_container_runtime"].default is True
    assert SchedulingPolicy.from_settings(
        settings(scheduler_require_container_runtime=True)
    ).require_container_runtime
