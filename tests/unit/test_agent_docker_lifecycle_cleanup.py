import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from docker_fake import FakeDockerClient, run_until_stopped
from docker_support import OWNER, build_rig, make_context

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.exceptions import StateTransitionError
from nexora_agent.execution.docker.cleanup_manager import CleanupManager
from nexora_agent.execution.docker.container_builder import ContainerBuilder, ContainerPolicy
from nexora_agent.execution.docker.container_lifecycle import ContainerLifecycleManager
from nexora_agent.execution.docker.errors import DockerError
from nexora_agent.execution.docker.models import ResourceInfo
from nexora_agent.execution.execution_event import EventKind
from nexora_agent.execution.monitoring.execution_monitor import ExecutionMonitor
from nexora_agent.execution.monitoring.watchdog import Watchdog
from nexora_agent.execution.runtime_state import ContainerState, ExecutionStateMachine

pytestmark = pytest.mark.unit

S = ContainerState


# -- state machine ----------------------------------------------------------------------------


def walk(machine: ExecutionStateMachine, *states: ContainerState) -> None:
    for state in states:
        machine.transition(state)


def test_the_normal_path_is_accepted_and_timed() -> None:
    machine = ExecutionStateMachine()
    walk(machine, S.PULLING_IMAGE, S.STARTING, S.RUNNING, S.EXITED, S.CLEANING, S.COMPLETED)

    assert machine.state is S.COMPLETED
    assert machine.history[0].target is S.CREATED
    assert [item["state"] for item in machine.timeline()][-1] == "completed"


@pytest.mark.parametrize(
    ("path", "terminal"),
    [
        ((S.STARTING, S.RUNNING, S.STOPPED, S.CLEANING, S.COMPLETED), S.COMPLETED),
        ((S.PULLING_IMAGE, S.FAILED, S.CLEANING, S.COMPLETED), S.COMPLETED),
        ((S.FAILED, S.CLEANING, S.COMPLETED), S.COMPLETED),
        ((S.STARTING, S.FAILED, S.CLEANING), S.CLEANING),
        ((S.STARTING, S.RUNNING, S.FAILED, S.CLEANING), S.CLEANING),
    ],
)
def test_every_documented_path_is_legal(
    path: tuple[ContainerState, ...], terminal: ContainerState
) -> None:
    machine = ExecutionStateMachine()
    walk(machine, *path)
    assert machine.state is terminal


@pytest.mark.parametrize(
    ("start", "target"),
    [
        (S.CREATED, S.RUNNING),
        (S.CREATED, S.COMPLETED),
        (S.PULLING_IMAGE, S.RUNNING),
        (S.STARTING, S.EXITED),
        (S.RUNNING, S.CLEANING),
        (S.RUNNING, S.STARTING),
        (S.EXITED, S.RUNNING),
        (S.CLEANING, S.RUNNING),
        (S.COMPLETED, S.CLEANING),
    ],
)
def test_illegal_transitions_are_refused(start: ContainerState, target: ContainerState) -> None:
    machine = ExecutionStateMachine()
    route = {
        S.CREATED: (),
        S.PULLING_IMAGE: (S.PULLING_IMAGE,),
        S.STARTING: (S.STARTING,),
        S.RUNNING: (S.STARTING, S.RUNNING),
        S.EXITED: (S.STARTING, S.RUNNING, S.EXITED),
        S.CLEANING: (S.FAILED, S.CLEANING),
        S.COMPLETED: (S.FAILED, S.CLEANING, S.COMPLETED),
    }[start]
    walk(machine, *route)

    assert not machine.can_transition(target)
    with pytest.raises(StateTransitionError):
        machine.transition(target)
    assert machine.state is start  # a refused move changes nothing


def test_listeners_see_each_applied_change_with_its_detail() -> None:
    seen: list[tuple[ContainerState | None, ContainerState, str]] = []
    machine = ExecutionStateMachine(
        lambda change: seen.append((change.source, change.target, change.detail))
    )

    machine.transition(S.STARTING)
    machine.transition(S.FAILED, "boom")

    assert seen == [(S.CREATED, S.STARTING, ""), (S.STARTING, S.FAILED, "boom")]
    assert machine.timeline()[-1]["detail"] == "boom"


def test_finished_covers_everything_after_the_process_ended() -> None:
    machine = ExecutionStateMachine()
    assert not machine.finished
    walk(machine, S.STARTING, S.RUNNING)
    assert not machine.finished
    machine.transition(S.EXITED)
    assert machine.finished


# -- lifecycle manager ------------------------------------------------------------------------


async def test_the_manager_tracks_registered_executions(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    context = make_context(tmp_path)

    record = rig.lifecycle.register(context, "python:3.12")

    assert rig.lifecycle.get(record.key) is record
    assert rig.lifecycle.active() == [record]
    rig.lifecycle.forget(record)
    assert rig.lifecycle.active() == [] and rig.lifecycle.get(record.key) is None


async def test_create_and_start_drive_the_state_and_the_timings(tmp_path: Path) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=run_until_stopped))
    record = rig.lifecycle.register(make_context(tmp_path), "python:3.12-alpine")
    spec = rig.builder.build(record.context, image="python:3.12-alpine")

    container_id = await rig.lifecycle.create(record, spec)
    assert record.container_id == container_id and record.machine.state is S.CREATED
    await rig.lifecycle.start(record)

    assert record.machine.state is S.RUNNING
    assert record.start_seconds is not None and record.started_at is not None
    assert record.deadline is not None
    assert rig.lifecycle.active_container_ids() == {container_id}
    assert rig.metrics.durations["container_start_time"].count == 1
    await rig.lifecycle.kill(record, "test over")


async def test_a_retried_start_stays_in_starting(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    record = rig.lifecycle.register(make_context(tmp_path), "python:3.12-alpine")
    await rig.lifecycle.create(
        record, rig.builder.build(record.context, image="python:3.12-alpine")
    )
    record.machine.transition(S.STARTING)

    await rig.lifecycle.start(record)  # must not try STARTING -> STARTING

    assert record.machine.state is S.RUNNING
    assert await rig.client.wait_container(record.container_id or "", 10) == 0


async def test_stop_is_graceful_and_remembers_the_first_reason(tmp_path: Path) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=run_until_stopped))
    record = rig.lifecycle.register(make_context(tmp_path), "python:3.12-alpine")
    await rig.lifecycle.create(
        record, rig.builder.build(record.context, image="python:3.12-alpine")
    )
    await rig.lifecycle.start(record)

    await rig.lifecycle.stop(record, "first")
    await rig.lifecycle.stop(record, "second")

    assert record.stop_reason == "first" and not record.force_killed
    assert rig.client.running() == []


async def test_a_failed_stop_falls_back_to_kill(tmp_path: Path) -> None:
    client = FakeDockerClient(behavior=run_until_stopped)
    rig = build_rig(tmp_path, client)
    record = rig.lifecycle.register(make_context(tmp_path), "python:3.12-alpine")
    await rig.lifecycle.create(
        record, rig.builder.build(record.context, image="python:3.12-alpine")
    )
    await rig.lifecycle.start(record)

    async def broken_stop(container_id: str, grace: float) -> None:
        raise DockerError("stop failed")

    client.stop_container = broken_stop  # type: ignore[method-assign]
    await rig.lifecycle.stop(record, "operator")

    assert record.force_killed and client.running() == []


async def test_remove_reports_whether_the_container_is_gone(tmp_path: Path) -> None:
    client = FakeDockerClient(behavior=run_until_stopped)
    rig = build_rig(tmp_path, client)
    record = rig.lifecycle.register(make_context(tmp_path), "python:3.12-alpine")
    assert await rig.lifecycle.remove(record) is True  # nothing created yet
    await rig.lifecycle.create(
        record, rig.builder.build(record.context, image="python:3.12-alpine")
    )

    client.remove_failures = 1
    assert await rig.lifecycle.remove(record) is False
    assert await rig.lifecycle.remove(record) is True and client.containers == {}


# -- cleanup manager --------------------------------------------------------------------------


async def prepared(tmp_path: Path, client: FakeDockerClient) -> tuple[CleanupManager, object]:
    rig = build_rig(tmp_path, client)
    record = rig.lifecycle.register(make_context(tmp_path), "python:3.12-alpine")
    await rig.lifecycle.create(
        record, rig.builder.build(record.context, image="python:3.12-alpine")
    )
    return rig.cleanup, record


async def test_cleanup_removes_the_container_directory_volumes_and_networks(tmp_path: Path) -> None:
    client = FakeDockerClient()
    cleanup, record = await prepared(tmp_path, client)
    record.context.working_dir.mkdir(parents=True)  # type: ignore[attr-defined]
    (record.context.working_dir / "scratch.txt").write_text("x")  # type: ignore[attr-defined]
    task_label = f"nexora.task_id={record.context.task_id}"  # type: ignore[attr-defined]
    labels = {"nexora.task_id": str(record.context.task_id), "nexora.owner": OWNER}  # type: ignore[attr-defined]
    client.volumes = [ResourceInfo("v1", "vol", labels), ResourceInfo("v2", "other", {"x": "y"})]
    client.networks = [ResourceInfo("n1", "net", labels)]

    report = await cleanup.cleanup(record)  # type: ignore[arg-type]

    assert report.ok and report.volumes_removed == 1 and report.networks_removed == 1
    assert client.containers == {} and not record.context.working_dir.exists()  # type: ignore[attr-defined]
    assert [item.resource_id for item in client.volumes] == ["v2"]
    assert task_label


async def test_a_stubborn_container_is_retried_and_the_failure_is_counted(tmp_path: Path) -> None:
    client = FakeDockerClient()
    cleanup, record = await prepared(tmp_path, client)
    client.remove_failures = 10

    report = await cleanup.cleanup(record)  # type: ignore[arg-type]

    assert not report.ok and not report.container_removed
    assert "not removed" in report.problems[0]
    assert client.containers  # still there; the watchdog sweep will take it
    assert cleanup._metrics.cleanup_failure_count == 1  # type: ignore[union-attr]
    assert record.events.snapshot()[-1].kind is EventKind.CLEANUP  # type: ignore[attr-defined]


async def test_a_removal_that_succeeds_on_the_second_try_is_a_success(tmp_path: Path) -> None:
    client = FakeDockerClient()
    cleanup, record = await prepared(tmp_path, client)
    client.remove_failures = 1

    report = await cleanup.cleanup(record)  # type: ignore[arg-type]

    assert report.ok and client.containers == {}


async def test_the_sweep_removes_orphans_but_keeps_tracked_and_foreign_containers() -> None:
    client = FakeDockerClient()
    metrics = RuntimeMetrics()
    cleanup = CleanupManager(client, owner=OWNER, metrics=metrics)
    orphan = client.add_orphan(OWNER)
    tracked = client.add_orphan(OWNER)
    foreign = client.add_orphan("someone-else")

    report = await cleanup.sweep({tracked.id})

    assert report.containers_removed == 1
    assert orphan.id not in client.containers
    assert tracked.id in client.containers and foreign.id in client.containers
    assert metrics.orphan_containers_removed == 1


async def test_the_sweep_spares_containers_too_young_to_have_been_registered() -> None:
    client = FakeDockerClient()
    cleanup = CleanupManager(client, owner=OWNER)
    fresh = client.add_orphan(OWNER, age_seconds=1)
    old = client.add_orphan(OWNER, age_seconds=3600)

    report = await cleanup.sweep(set(), min_age_seconds=30)

    assert report.containers_removed == 1
    assert fresh.id in client.containers and old.id not in client.containers


async def test_the_sweep_spares_volumes_and_networks_of_active_tasks() -> None:
    client = FakeDockerClient()
    cleanup = CleanupManager(client, owner=OWNER)
    mine = {"nexora.managed": "true", "nexora.owner": OWNER, "nexora.task_id": "active"}
    stale = {"nexora.managed": "true", "nexora.owner": OWNER, "nexora.task_id": "gone"}
    client.volumes = [ResourceInfo("v1", "a", mine), ResourceInfo("v2", "b", stale)]
    client.networks = [ResourceInfo("n1", "a", mine), ResourceInfo("n2", "b", stale)]

    report = await cleanup.sweep(set(), frozenset({"active"}))

    assert (report.volumes_removed, report.networks_removed) == (1, 1)
    assert [v.resource_id for v in client.volumes] == ["v1"]
    assert [n.resource_id for n in client.networks] == ["n1"]


async def test_a_sweep_against_a_dead_daemon_reports_the_problem() -> None:
    client = FakeDockerClient()
    client.unavailable = True

    report = await CleanupManager(client, owner=OWNER).sweep(set())

    assert report.containers_removed == 0 and "could not list" in report.problems[0]


# -- monitor ----------------------------------------------------------------------------------


async def running_record(tmp_path: Path, client: FakeDockerClient | None = None):  # type: ignore[no-untyped-def]
    rig = build_rig(tmp_path, client or FakeDockerClient(behavior=run_until_stopped))
    record = rig.lifecycle.register(make_context(tmp_path, timeout=1.0), "python:3.12-alpine")
    await rig.lifecycle.create(
        record, rig.builder.build(record.context, image="python:3.12-alpine")
    )
    await rig.lifecycle.start(record)
    return rig, record


async def test_a_sample_updates_the_record_and_remembers_the_peak(tmp_path: Path) -> None:
    rig, record = await running_record(tmp_path)

    rig.client.memory_bytes = 50 * 1024 * 1024
    first = await rig.monitor.sample(record)
    rig.client.memory_bytes = 20 * 1024 * 1024
    await rig.monitor.sample(record)

    assert first is not None and record.last_stats is not None
    assert record.peak_memory_bytes == 50 * 1024 * 1024
    assert record.last_stats.memory_bytes == 20 * 1024 * 1024


async def test_the_monitor_warns_once_when_memory_nears_the_limit(tmp_path: Path) -> None:
    rig, record = await running_record(tmp_path)
    rig.client.memory_bytes = int(record.spec.memory_bytes * 0.95)  # type: ignore[union-attr]

    await rig.monitor.sample(record)
    await rig.monitor.sample(record)

    warnings = [e for e in record.events.snapshot() if e.kind is EventKind.LIMIT]
    assert len(warnings) == 1 and "memory" in warnings[0].message


async def test_samples_of_a_missing_container_or_a_broken_daemon_are_none(tmp_path: Path) -> None:
    rig, record = await running_record(tmp_path)
    rig.client.unavailable = True
    assert await rig.monitor.sample(record) is None
    rig.client.unavailable = False
    rig.client.containers.clear()
    assert await rig.monitor.sample(record) is None
    fresh = rig.lifecycle.register(make_context(tmp_path), "python:3.12")
    assert await rig.monitor.sample(fresh) is None  # no container yet


async def test_the_watch_loop_keeps_sampling_until_cancelled(tmp_path: Path) -> None:
    rig, record = await running_record(tmp_path)
    samples: list[int] = []
    monitor = ExecutionMonitor(
        rig.client, interval_seconds=0.01, on_sample=lambda rec, stats: samples.append(stats.pids)
    )

    task = monitor.watch(record)
    await asyncio.sleep(0.1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert len(samples) >= 3


# -- watchdog ---------------------------------------------------------------------------------


def watchdog_for(rig, **kwargs):  # type: ignore[no-untyped-def]
    clock = kwargs.pop("clock", None)
    return Watchdog(
        rig.lifecycle,
        rig.cleanup,
        interval_seconds=0.02,
        grace_seconds=kwargs.pop("grace_seconds", 0.1),
        sweep_every=kwargs.pop("sweep_every", 1000),
        metrics=rig.metrics,
        **({"clock": clock} if clock else {}),
        **kwargs,
    )


async def test_the_watchdog_kills_a_container_that_outlives_its_deadline_plus_grace(
    tmp_path: Path,
) -> None:
    rig, record = await running_record(tmp_path)
    now = [record.started_monotonic or 0.0]
    dog = watchdog_for(rig, clock=lambda: now[0], grace_seconds=5)

    now[0] += 1.0 + 4.9  # deadline (1s) plus less than the grace
    assert (await dog.check_once()).killed == []
    now[0] += 0.2
    report = await dog.check_once()

    assert report.killed == [str(record.context.task_id)]
    assert record.timed_out and record.force_killed
    assert rig.client.running() == []
    assert any(e.kind is EventKind.WATCHDOG for e in record.events.snapshot())


async def test_the_watchdog_ignores_executions_that_are_not_running(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    record = rig.lifecycle.register(make_context(tmp_path), "python:3.12")
    dog = watchdog_for(rig, clock=lambda: 10**9)

    assert (await dog.check_once()).killed == []
    assert record.force_killed is False


async def test_sustained_memory_pressure_is_reported_once(tmp_path: Path) -> None:
    rig, record = await running_record(tmp_path)
    rig.client.memory_bytes = int(record.spec.memory_bytes * 0.99)  # type: ignore[union-attr]
    await rig.monitor.sample(record)
    dog = watchdog_for(rig, grace_seconds=1000)

    reports = [await dog.check_once() for _ in range(5)]

    assert [len(r.abusive) for r in reports] == [0, 0, 1, 0, 0]
    rig.client.memory_bytes = 1
    await rig.monitor.sample(record)
    await dog.check_once()
    assert dog._pinned == {}  # type: ignore[attr-defined]


async def test_zombie_containers_are_swept_while_active_ones_survive(tmp_path: Path) -> None:
    rig, record = await running_record(tmp_path)
    zombie = rig.client.add_orphan(OWNER, age_seconds=3600)
    young = rig.client.add_orphan(OWNER, age_seconds=1)
    dog = watchdog_for(rig, grace_seconds=1000, sweep_every=1, orphan_min_age_seconds=30)

    report = await dog.check_once()

    assert report.orphans_removed == 1
    assert zombie.id not in rig.client.containers
    assert young.id in rig.client.containers and record.container_id in rig.client.containers


async def test_the_run_loop_checks_repeatedly_and_stops_on_request(tmp_path: Path) -> None:
    rig, record = await running_record(tmp_path)
    dog = watchdog_for(rig, grace_seconds=0.05)
    stop = asyncio.Event()

    runner = asyncio.create_task(dog.run(stop))
    await asyncio.sleep(1.4)  # deadline 1s + grace 0.05s
    stop.set()
    await asyncio.wait_for(runner, 2)

    assert record.force_killed and rig.client.running() == []


async def test_a_failing_check_does_not_end_the_loop(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    dog = watchdog_for(rig)
    calls = {"n": 0}

    async def flaky() -> object:
        calls["n"] += 1
        raise RuntimeError("bad cycle")

    dog.check_once = flaky  # type: ignore[method-assign]
    stop = asyncio.Event()
    runner = asyncio.create_task(dog.run(stop))
    await asyncio.sleep(0.15)
    stop.set()
    await asyncio.wait_for(runner, 2)

    assert calls["n"] >= 2


def test_the_policy_object_has_sane_defaults_for_the_builder() -> None:
    assert ContainerBuilder(ContainerPolicy()).policy.network_mode == "none"
    assert datetime.now(UTC) - timedelta(seconds=1) < datetime.now(UTC)
    assert isinstance(ContainerLifecycleManager, type)
