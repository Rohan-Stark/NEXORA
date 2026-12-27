import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from scheduler_support import EPOCH, POLICY, request, snapshot

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.domain.enums import NodeStatus, OsType, TaskStatus
from nexora_coordinator.domain.readmodels import AllocationData
from nexora_coordinator.services.scheduler.enums import PlacementStrategy, RejectionCode
from nexora_coordinator.services.scheduler.explainability_engine import (
    ExplainabilityEngine,
    summarize,
)
from nexora_coordinator.services.scheduler.metrics import SchedulerMetrics
from nexora_coordinator.services.scheduler.models import (
    MAX_EXPLAINED_CANDIDATES,
    ScoreWeights,
    TaskRequirement,
)
from nexora_coordinator.services.scheduler.placement_engine import DefaultPlacementEngine
from nexora_coordinator.services.scheduler.scheduler_service import SchedulerService
from nexora_coordinator.services.scheduler.scoring_engine import ScoringEngine
from nexora_coordinator.services.scheduler.selectors import HighestScoreSelector

pytestmark = pytest.mark.unit

SCORING = ScoringEngine()


def total(node_kwargs: dict[str, object], **task: object) -> float:
    return SCORING.score(snapshot(**node_kwargs), request(**task), POLICY).total  # type: ignore[arg-type]


# -- scoring ----------------------------------------------------------------------------


def test_the_default_weights_are_cpu_30_ram_30_gpu_25_health_10_failures_5() -> None:
    weights = ScoreWeights().normalized()
    assert weights == pytest.approx(
        {"cpu": 0.30, "ram": 0.30, "gpu": 0.25, "health": 0.10, "failures": 0.05}
    )
    assert sum(weights.values()) == pytest.approx(1.0)


def test_weights_are_normalised_so_only_ratios_matter() -> None:
    assert ScoreWeights(3, 3, 2.5, 1, 0.5).normalized() == pytest.approx(
        ScoreWeights().normalized()
    )


def test_all_zero_or_negative_weights_are_rejected() -> None:
    with pytest.raises(ValueError, match="weight"):
        ScoreWeights(0, 0, 0, 0, 0)
    with pytest.raises(ValueError, match="weight"):
        ScoreWeights(cpu=-1)


def test_a_node_with_more_free_cpu_scores_higher() -> None:
    busy = total({"cpu_usage": 80.0, "reserved_cpu": 5})
    idle = total({"cpu_usage": 5.0, "reserved_cpu": 0})
    assert idle > busy


def test_a_node_with_more_free_ram_scores_higher() -> None:
    tight = total({"ram_usage": 85.0, "reserved_mem": 12_000})
    roomy = total({"ram_usage": 20.0, "reserved_mem": 1_000})
    assert roomy > tight


def test_more_cores_and_memory_beat_fewer_for_the_same_task() -> None:
    small = total({"cpu_cores": 4, "ram_mib": 8192, "cpu_usage": None, "ram_usage": None})
    large = total({"cpu_cores": 32, "ram_mib": 65_536, "cpu_usage": None, "ram_usage": None})
    assert large > small


def test_scores_stay_between_zero_and_one_hundred() -> None:
    extremes = [
        snapshot(cpu_usage=0.0, ram_usage=0.0, age=0),
        snapshot(cpu_usage=100.0, ram_usage=100.0, age=39.0, failures=9, reserved_cpu=7),
        snapshot(gpu="RTX", gpu_usage=100.0),
    ]
    for node in extremes:
        for task in (request(), request(gpu=True)):
            assert 0.0 <= SCORING.score(node, task, POLICY).total <= 100.0


def test_an_idle_gpu_node_is_less_attractive_for_a_task_that_does_not_need_the_gpu() -> None:
    plain = total({})
    gpu_node = total({"gpu": "RTX 4090", "gpu_usage": 0.0})
    assert gpu_node < plain


def test_a_gpu_task_prefers_the_less_busy_gpu() -> None:
    idle = total({"gpu": "RTX", "gpu_usage": 5.0}, gpu=True)
    loaded = total({"gpu": "RTX", "gpu_usage": 90.0}, gpu=True)
    assert idle > loaded


def test_fresh_heartbeats_score_better_health_than_nearly_stale_ones() -> None:
    fresh = SCORING.score(snapshot(age=1), request(), POLICY).component("health").value
    aging = SCORING.score(snapshot(age=30), request(), POLICY).component("health").value
    assert fresh == pytest.approx(100.0)
    assert aging < fresh


def test_recent_failures_lower_the_score() -> None:
    clean = total({})
    flaky = total({"failures": 2})
    assert flaky < clean
    assert SCORING.score(snapshot(failures=2), request(), POLICY).component("failures").value == 0.0


def test_the_breakdown_contains_all_five_components_that_sum_to_the_total() -> None:
    score = SCORING.score(snapshot(), request(), POLICY)
    assert [item.name for item in score.components] == ["cpu", "ram", "gpu", "health", "failures"]
    assert sum(item.weighted for item in score.components) == pytest.approx(score.total, abs=0.05)
    assert all(item.detail for item in score.components)


def test_changing_the_weights_changes_the_winner() -> None:
    cpu_rich = snapshot("cpu-rich", cpu_usage=5.0, ram_usage=80.0, reserved_mem=6000)
    ram_rich = snapshot("ram-rich", cpu_usage=70.0, ram_usage=10.0, reserved_cpu=4)
    cpu_first = replace(POLICY, weights=ScoreWeights(cpu=1, ram=0, gpu=0, health=0, failures=0))
    ram_first = replace(POLICY, weights=ScoreWeights(cpu=0, ram=1, gpu=0, health=0, failures=0))
    engine = DefaultPlacementEngine()
    task = request()
    assert engine.decide(task, [cpu_rich, ram_rich], cpu_first).selected.node.hostname == "cpu-rich"  # type: ignore[union-attr]
    assert engine.decide(task, [cpu_rich, ram_rich], ram_first).selected.node.hostname == "ram-rich"  # type: ignore[union-attr]


def test_pack_strategy_prefers_the_busier_node_that_still_fits() -> None:
    busy = snapshot("busy", cpu_usage=50.0, ram_usage=50.0, reserved_cpu=3, reserved_mem=4000)
    idle = snapshot("idle", cpu_usage=5.0, ram_usage=10.0)
    engine = DefaultPlacementEngine()
    spread = engine.decide(request(), [busy, idle], POLICY)
    pack = engine.decide(request(), [busy, idle], replace(POLICY, strategy=PlacementStrategy.PACK))
    assert spread.selected is not None and spread.selected.node.hostname == "idle"
    assert pack.selected is not None and pack.selected.node.hostname == "busy"


# -- selection --------------------------------------------------------------------------


def evaluate(nodes: list, task=None, policy=POLICY):  # type: ignore[no-untyped-def]
    return DefaultPlacementEngine().decide(task or request(), nodes, policy)


def test_the_selector_returns_none_without_feasible_candidates() -> None:
    result = evaluate([snapshot(status=NodeStatus.OFFLINE)])
    assert HighestScoreSelector().select(result.evaluations) is None
    assert HighestScoreSelector().select([]) is None


def test_ties_prefer_the_node_with_fewer_running_tasks() -> None:
    a = snapshot("a", active=2)
    b = snapshot("b", active=0)
    # identical measured load and reservations so scores tie; only active task counts differ
    forward = evaluate([a, b])
    backward = evaluate([b, a])
    assert forward.evaluations[0].score is not None
    assert forward.evaluations[0].score == forward.evaluations[1].score
    assert forward.selected is not None and forward.selected.node.hostname == "b"
    assert backward.selected is not None and backward.selected.node.hostname == "b"


def test_ties_prefer_lower_measured_cpu_with_unknown_last() -> None:
    # reserved_cpu=4 on 8 cores gives 55.6% reserved > 50% measured, so CPU scores tie
    unknown = snapshot("unknown", reserved_cpu=4, cpu_usage=None, active=1)
    higher = snapshot("higher", reserved_cpu=4, cpu_usage=40.0, active=1)
    lower = snapshot("lower", reserved_cpu=4, cpu_usage=10.0, active=1)
    result = evaluate([unknown, higher, lower])
    scores = {item.node.hostname: item.score.total for item in result.evaluations if item.score}
    assert scores["unknown"] == scores["higher"] == scores["lower"]
    assert result.selected is not None and result.selected.node.hostname == "lower"
    no_lower = evaluate([unknown, higher])
    assert no_lower.selected is not None and no_lower.selected.node.hostname == "higher"


def test_identical_nodes_resolve_deterministically_by_registration_then_id() -> None:
    early = snapshot("early", registered_offset=0)
    late = snapshot("late", registered_offset=10)
    assert evaluate([late, early]).selected.node.hostname == "early"  # type: ignore[union-attr]
    assert evaluate([early, late]).selected.node.hostname == "early"  # type: ignore[union-attr]

    # Same score, active count, CPU usage, and registration timestamp -> smallest node_id wins
    first = snapshot("alpha", registered_offset=0)
    second = snapshot("beta", registered_offset=0)
    expected = min(first, second, key=lambda item: str(item.node_id))
    assert evaluate([first, second]).selected.node.node_id == expected.node_id  # type: ignore[union-attr]
    assert evaluate([second, first]).selected.node.node_id == expected.node_id  # type: ignore[union-attr]


def test_runner_up_is_deterministic_when_multiple_feasible_nodes_tie() -> None:
    winner = snapshot("winner", active=0)
    tie_b = snapshot("node-b", active=1)
    tie_a = snapshot("node-a", active=1)
    forward = evaluate([winner, tie_b, tie_a]).explanation
    backward = evaluate([tie_a, tie_b, winner]).explanation
    forward_runner_up = next(r for r in forward.reasons if "runner-up" in r)
    backward_runner_up = next(r for r in backward.reasons if "runner-up" in r)
    assert forward_runner_up == backward_runner_up
    assert "node-a" in forward_runner_up


# -- placement scenarios -----------------------------------------------------------------


def test_a_gpu_task_goes_to_the_gpu_node() -> None:
    cpu_only = snapshot("cpu-node", cpu_usage=2.0)
    gpu_node = snapshot("gpu-node", gpu="RTX 4090", cpu_usage=30.0, gpu_usage=10.0)
    result = evaluate([cpu_only, gpu_node], request(gpu=True))
    assert result.decision.outcome == "placed"
    assert result.selected is not None and result.selected.node.hostname == "gpu-node"
    cpu_eval = next(item for item in result.evaluations if item.node.hostname == "cpu-node")
    assert RejectionCode.GPU_REQUIRED in cpu_eval.rejections


def test_an_ios_build_goes_to_the_mac_node() -> None:
    linux = snapshot("linux", cpu_usage=1.0)
    windows = snapshot("win", os_type=OsType.WINDOWS, cpu_usage=1.0)
    mac = snapshot("mac", os_type=OsType.MACOS, cpu_usage=60.0)
    result = evaluate([linux, windows, mac], request(os_type=OsType.MACOS, name="ios-build"))
    assert result.selected is not None and result.selected.node.hostname == "mac"
    assert result.decision.candidates and sum(c.accepted for c in result.decision.candidates) == 1


def test_a_backend_build_uses_the_least_loaded_compatible_node() -> None:
    nodes = [
        snapshot("busy", cpu_usage=85.0, ram_usage=70.0, reserved_cpu=5),
        snapshot("light", cpu_usage=10.0, ram_usage=25.0),
        snapshot("mac", os_type=OsType.MACOS, cpu_usage=0.0, ram_usage=5.0),
    ]
    result = evaluate(nodes, request(os_type=OsType.LINUX, cpu_cores=2, memory_mib=2048))
    assert result.selected is not None and result.selected.node.hostname == "light"


def test_a_task_nobody_can_run_is_unschedulable_with_reasons() -> None:
    nodes = [
        snapshot("small", cpu_cores=2, ram_mib=2048),
        snapshot("off", status=NodeStatus.OFFLINE),
    ]
    result = evaluate(nodes, request(cpu_cores=16, memory_mib=65_536))
    assert result.selected is None
    assert result.decision.outcome == "unschedulable"
    assert result.decision.node_id is None
    assert "insufficient_cpu" in result.decision.summary
    assert result.explanation.outcome == "unschedulable"
    assert result.explanation.reasons


def test_an_empty_scope_is_unschedulable() -> None:
    result = evaluate([])
    assert result.decision.summary == "unschedulable: no nodes are registered"
    assert result.explanation.reasons == ("No nodes are registered for this scope",)


def test_a_node_a_task_just_failed_over_from_is_not_chosen_again() -> None:
    bad = snapshot("bad", cpu_usage=1.0)
    ok = snapshot("ok", cpu_usage=60.0)
    result = evaluate([bad, ok], request(excluded=frozenset({bad.node_id})))
    assert result.selected is not None and result.selected.node.hostname == "ok"


def test_timings_are_recorded() -> None:
    timings = evaluate([snapshot()]).timings
    assert timings.total_seconds >= timings.filter_seconds >= 0
    assert timings.score_seconds >= 0


def test_only_feasible_nodes_are_scored() -> None:
    result = evaluate([snapshot("ok"), snapshot("off", status=NodeStatus.OFFLINE)])
    scored = {item.node.hostname: item.score for item in result.evaluations}
    assert scored["ok"] is not None and scored["off"] is None
    assert len(result.feasible) == 1


# -- explainability ----------------------------------------------------------------------


def test_the_explanation_states_gpu_cpu_ram_and_health_reasons() -> None:
    node = snapshot("gpu-box", gpu="RTX 4090", cpu_usage=28.0, ram_usage=40.0, gpu_usage=5.0)
    other = snapshot("other", cpu_usage=60.0)
    explanation = evaluate([node, other], request(gpu=True)).explanation
    text = " ".join(explanation.reasons)
    assert explanation.outcome == "placed"
    assert explanation.selected_hostname == "gpu-box"
    assert "GPU" in text and "CPU" in text and "RAM" in text and "Placement score" in text
    assert "filtered out" in text
    assert explanation.feasible == 1 and explanation.evaluated == 2


def test_the_explanation_includes_active_and_pending_task_counts() -> None:
    node = snapshot("worker-1", active=3, queue_depth=1)
    explanation = evaluate([node]).explanation
    assert "Active/pending tasks on node: 3 (1 awaiting start)" in explanation.reasons
    assert "Active/pending tasks on node: 3 (1 awaiting start)" in explanation.render()


def test_a_runner_up_is_named_when_several_nodes_are_feasible() -> None:
    explanation = evaluate([snapshot("a", cpu_usage=5), snapshot("b", cpu_usage=50)]).explanation
    assert any("runner-up" in reason for reason in explanation.reasons)


def test_the_winner_is_independent_of_input_order() -> None:
    nodes = [snapshot(f"n{i}", cpu_usage=10.0 + i, registered_offset=i) for i in range(6)]
    forward = evaluate(nodes).selected
    backward = evaluate(list(reversed(nodes))).selected
    assert forward is not None and backward is not None
    assert forward.node.node_id == backward.node.node_id


# -- dry-run parity ----------------------------------------------------------------------


class _FixedClock(Clock):
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class _FakeUoW:
    def __init__(self) -> None:
        self.scheduler_events = SimpleNamespace(
            failure_counts=AsyncMock(return_value={}),
            failed_nodes_for_tasks=AsyncMock(return_value={}),
        )

    async def __aenter__(self) -> "_FakeUoW":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


async def test_evaluate_candidates_matches_schedule_task_without_side_effects() -> None:
    node_busy = SimpleNamespace(
        id=uuid4(),
        hostname="busy",
        status=NodeStatus.ONLINE,
        docker_available=True,
        os_type=OsType.LINUX,
        cpu_cores=8,
        ram_total_mib=16_384,
        gpu_present=False,
        gpu_model=None,
        last_seen_at=EPOCH,
        registered_at=EPOCH,
    )
    node_light = SimpleNamespace(
        id=uuid4(),
        hostname="light",
        status=NodeStatus.ONLINE,
        docker_available=True,
        os_type=OsType.LINUX,
        cpu_cores=8,
        ram_total_mib=16_384,
        gpu_present=False,
        gpu_model=None,
        last_seen_at=EPOCH,
        registered_at=EPOCH,
    )
    task = SimpleNamespace(
        id=uuid4(),
        name="build-api",
        owner_scope="team:alpha",
        status=TaskStatus.QUEUED,
        attempt=0,
        req_cpu_cores=Decimal("2"),
        req_memory_mib=1024,
        req_gpu=False,
        req_gpu_model=None,
        req_os_type=OsType.LINUX,
        priority=10,
        timeout_seconds=300,
        placement=None,
    )
    metrics_by_node = {
        node_busy.id: SimpleNamespace(
            recorded_at=EPOCH,
            cpu_usage_percent=75.0,
            ram_usage_percent=60.0,
            gpu_usage_percent=None,
        ),
        node_light.id: SimpleNamespace(
            recorded_at=EPOCH,
            cpu_usage_percent=10.0,
            ram_usage_percent=20.0,
            gpu_usage_percent=None,
        ),
    }
    allocations = {
        node_busy.id: AllocationData(Decimal("2"), 2048, False, 2),
        node_light.id: AllocationData(Decimal("0"), 0, False, 0),
    }
    tasks = SimpleNamespace(
        find=AsyncMock(return_value=task),
        allocations_for_nodes=AsyncMock(return_value=allocations),
        pending_start_counts=AsyncMock(return_value={node_busy.id: 1}),
        assign=AsyncMock(),
        record_unschedulable=AsyncMock(),
    )
    nodes = SimpleNamespace(nodes_in_scope=AsyncMock(return_value=[node_busy, node_light]))
    heartbeats = SimpleNamespace(latest_metrics=AsyncMock(return_value=metrics_by_node))
    settings = SimpleNamespace(
        scheduler_strategy="spread",
        scheduler_allocatable_fraction=0.9,
        scheduler_overload_threshold_percent=95.0,
        scheduler_weight_cpu=0.30,
        scheduler_weight_ram=0.30,
        scheduler_weight_gpu=0.25,
        scheduler_weight_health=0.10,
        scheduler_weight_failures=0.05,
        scheduler_gpu_idle_penalty=60.0,
        agent_heartbeat_interval_seconds=5,
        failover_heartbeat_timeout_seconds=40,
        scheduler_require_container_runtime=True,
        failover_exclusion_seconds=300,
        failover_failure_window_seconds=300,
    )
    service = SchedulerService(
        uow_factory=_FakeUoW,  # type: ignore[arg-type]
        tasks=tasks,  # type: ignore[arg-type]
        nodes=nodes,  # type: ignore[arg-type]
        heartbeats=heartbeats,  # type: ignore[arg-type]
        failover=SimpleNamespace(),  # type: ignore[arg-type]
        settings=settings,  # type: ignore[arg-type]
        clock=_FixedClock(datetime(2026, 1, 1, 0, 0, 2, tzinfo=UTC)),
        metrics=SchedulerMetrics(),
    )

    dry_run = await service.evaluate_candidates(
        TaskRequirement.from_task(task),  # type: ignore[arg-type]
        task.owner_scope,
    )
    tasks.assign.assert_not_awaited()
    tasks.record_unschedulable.assert_not_awaited()

    scheduled = await service.schedule_task(task.id)
    tasks.assign.assert_awaited_once()

    assert dry_run.decision.outcome == scheduled.decision.outcome == "placed"
    assert dry_run.decision.node_id == scheduled.decision.node_id == node_light.id
    assert dry_run.decision.score == scheduled.decision.score
    assert dry_run.decision.strategy == scheduled.decision.strategy
    assert dry_run.decision.summary == scheduled.decision.summary
    assert [
        (c.node_id, c.accepted, c.score, c.rejections) for c in dry_run.decision.candidates
    ] == [
        (c.node_id, c.accepted, c.score, c.rejections) for c in scheduled.decision.candidates
    ]
    assert dry_run.explanation.reasons == scheduled.explanation.reasons


def test_the_explanation_json_is_serialisable_and_complete() -> None:
    explanation = evaluate([snapshot("a"), snapshot("b", status=NodeStatus.OFFLINE)]).explanation
    payload = json.loads(json.dumps(explanation.to_json()))
    assert {
        "format", "task", "outcome", "strategy", "scheduler_version", "selected", "summary", "reasons", "weights", "evaluated",
        "feasible", "candidates", "truncated", "requirement",
    } <= payload.keys()  # fmt: skip
    rejected = next(item for item in payload["candidates"] if not item["accepted"])
    assert rejected["rejections"] == ["node_offline"]
    accepted = next(item for item in payload["candidates"] if item["accepted"])
    assert [part["name"] for part in accepted["components"]] == [
        "cpu", "ram", "gpu", "health", "failures"
    ]  # fmt: skip


def test_rendering_produces_a_readable_report() -> None:
    text = evaluate([snapshot("alpha")]).explanation.render()
    assert "alpha" in text and "Task:" in text


def test_large_explanations_are_truncated_to_the_best_candidates() -> None:
    nodes = [
        snapshot(f"n{i:03d}", cpu_usage=float(i % 50)) for i in range(MAX_EXPLAINED_CANDIDATES + 25)
    ]
    explanation = evaluate(nodes).explanation
    assert len(explanation.candidates) == MAX_EXPLAINED_CANDIDATES
    assert explanation.truncated
    assert explanation.evaluated == len(nodes)
    assert explanation.candidates[0].accepted


def test_summarize_covers_each_outcome() -> None:
    placed = evaluate([snapshot("a")])
    assert summarize(placed.selected, placed.evaluations).startswith("placed on a")
    refused = evaluate([snapshot("a", status=NodeStatus.OFFLINE)])
    assert summarize(None, refused.evaluations) == "unschedulable: node_offline on 1 node(s)"


def test_the_explainer_works_standalone() -> None:
    result = evaluate([snapshot("a")])
    explanation = ExplainabilityEngine().explain(
        result.request, result.evaluations, result.selected, POLICY
    )
    assert explanation.selected_hostname == "a"
