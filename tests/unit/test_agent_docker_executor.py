import asyncio
import json
from pathlib import Path

import pytest
from docker_fake import (
    FakeDockerClient,
    exit_with,
    ignore_stop,
    run_out_of_memory,
    run_until_stopped,
)
from docker_support import CollectingSink, build_rig, make_context

from nexora_agent.exceptions import ExecutionFailure
from nexora_agent.execution.context import ResourceLimits
from nexora_agent.execution.docker.container_builder import LABEL_MANAGED
from nexora_agent.execution.docker.errors import (
    ContainerStartError,
    ImagePullError,
)
from nexora_agent.execution.execution_event import EventKind, ExecutionEventLog
from nexora_agent.execution.result import TerminationReason
from nexora_agent.logging.records import LogStream

pytestmark = pytest.mark.unit


def states(result: object) -> list[str]:
    container = result.container  # type: ignore[attr-defined]
    return [entry["state"] for entry in container.lifecycle]


# -- the happy path ---------------------------------------------------------------------------


async def test_a_python_task_runs_in_a_container_and_its_output_is_captured(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    sink = CollectingSink()

    result = await rig.engine.execute(make_context(tmp_path, sink=sink))

    assert result.success
    assert result.termination_reason is TerminationReason.EXITED
    assert result.exit_code == 0
    assert result.stdout == "hello\n"
    assert sink.text(LogStream.STDOUT) == ["hello"]
    assert result.duration_seconds is not None and result.duration_seconds >= 0
    assert result.failure is None
    assert result.output_bytes == len("hello\n")
    assert rig.client.containers == {}  # cleaned up
    assert rig.metrics.cleanup_success_count == 1
    assert rig.lifecycle.active() == []


async def test_stdout_and_stderr_arrive_on_their_own_streams(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    sink = CollectingSink()
    code = "import sys; print('out'); print('err', file=sys.stderr)"

    result = await rig.engine.execute(make_context(tmp_path, ["python", "-c", code], sink=sink))

    assert sink.text(LogStream.STDOUT) == ["out"]
    assert sink.text(LogStream.STDERR) == ["err"]
    assert result.stderr == "err\n"


async def test_the_lifecycle_visits_every_state_in_order(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)

    result = await rig.engine.execute(make_context(tmp_path))

    assert states(result) == ["created", "starting", "running", "exited", "cleaning", "completed"]


async def test_a_missing_image_is_pulled_once_and_cached(tmp_path: Path) -> None:
    client = FakeDockerClient(images=())
    rig = build_rig(tmp_path, client)

    first = await rig.engine.execute(make_context(tmp_path, image="python:3.12"))
    second = await rig.engine.execute(make_context(tmp_path, image="python:3.12"))

    assert first.success and second.success
    assert client.pulls == ["python:3.12"]
    assert "pulling_image" in states(first)
    assert "pulling_image" not in states(second)
    assert first.container is not None and first.container.pull_seconds is not None
    assert second.container is not None and second.container.pull_seconds is None
    assert rig.metrics.image_pull_count == 1
    assert rig.metrics.durations["container_pull_time"].count == 1
    assert rig.metrics.durations["container_start_time"].count == 2


async def test_container_metadata_describes_the_run(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    limits = ResourceLimits(cpu_cores=2.0, memory_mib=256)

    result = await rig.engine.execute(make_context(tmp_path, limits=limits))

    container = result.container
    assert container is not None
    assert container.runtime == "docker"
    assert container.container_id and len(container.container_id) == 64
    assert container.image == "python:3.12-alpine"
    assert container.image_id == "sha256:python:3.12-alpine"
    assert container.start_seconds is not None
    assert container.limits["memory_mib"] == 256
    assert container.limits["cpu_cores"] == 2.0
    assert container.limits["network"] == "none"
    assert container.limits["read_only"] is True


async def test_events_are_emitted_in_order_to_the_context_log(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    log = ExecutionEventLog()

    await rig.engine.execute(make_context(tmp_path, events=log))

    kinds = [event.kind for event in log.snapshot()]
    assert kinds[0] is EventKind.STATE or EventKind.IMAGE in kinds
    messages = " | ".join(event.message for event in log.snapshot())
    assert "container running" in messages
    assert "container completed" in messages
    assert "cleanup finished" in messages


async def test_a_container_is_created_under_the_security_policy(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    context = make_context(tmp_path, environment={"GREETING": "hi"})

    await rig.engine.execute(context)

    (spec,) = rig.client.created
    assert spec.read_only is True
    assert spec.user == "65534:65534"
    assert spec.cap_drop == ("ALL",)
    assert "no-new-privileges" in spec.security_opt
    assert spec.network_mode == "none"
    assert spec.memory_bytes == 512 * 1024 * 1024
    assert spec.environment["GREETING"] == "hi"
    assert spec.environment["NEXORA_TASK_ID"] == str(context.task_id)
    assert spec.labels[LABEL_MANAGED] == "true"


async def test_an_empty_command_runs_the_images_default(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)

    result = await rig.engine.execute(make_context(tmp_path, []))

    assert result.success
    assert rig.client.created[0].command is None


async def test_a_single_shell_string_is_run_through_sh(tmp_path: Path) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=exit_with(0)))

    await rig.engine.execute(make_context(tmp_path, ["echo one && echo two"]))

    assert rig.client.created[0].command == ("/bin/sh", "-c", "echo one && echo two")


async def test_the_result_is_archived_on_the_node(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    context = make_context(tmp_path)

    await rig.engine.execute(context)

    archive = rig.archive_dir / f"{context.task_id}-1.json"
    document = json.loads(archive.read_text(encoding="utf-8"))
    assert document["result"]["stdout"] == "hello\n"
    assert document["result"]["container"]["runtime"] == "docker"
    assert any(event["kind"] == "cleanup" for event in document["events"])


# -- the task's own failures ------------------------------------------------------------------


async def test_a_non_zero_exit_is_an_execution_failure_with_advice(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)

    result = await rig.engine.execute(
        make_context(tmp_path, ["python", "-c", "import sys; sys.exit(3)"])
    )

    assert not result.success
    assert result.termination_reason is TerminationReason.EXITED
    assert result.exit_code == 3
    assert result.error_message == "the command exited with code 3"
    assert result.failure is not None
    assert result.failure["category"] == "execution"
    assert result.failure["retry"] == "do_not_retry"
    assert result.failure["recommendation"]
    assert rig.client.containers == {}


async def test_a_crashing_task_is_recorded_and_cleaned_up(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    sink = CollectingSink()

    result = await rig.engine.execute(
        make_context(tmp_path, ["python", "-c", "raise RuntimeError('boom')"], sink=sink)
    )

    assert result.exit_code == 1
    assert "RuntimeError: boom" in result.stderr
    assert result.failure is not None and result.failure["code"] == "non_zero_exit"
    assert rig.client.containers == {}
    assert rig.metrics.cleanup_success_count == 1


async def test_a_task_that_runs_too_long_is_stopped_and_reported_as_a_timeout(
    tmp_path: Path,
) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=run_until_stopped))

    result = await rig.engine.execute(make_context(tmp_path, ["sleep", "999"], timeout=0.3))

    assert result.termination_reason is TerminationReason.TIMEOUT
    assert result.exit_code is None
    assert result.error_message == "task exceeded its timeout of 0.3 seconds"
    assert result.failure is not None and result.failure["category"] == "timeout"
    assert result.failure["retry"] == "do_not_retry"
    assert "stopped" in states(result)
    assert rig.client.containers == {}


async def test_a_container_that_ignores_stop_is_killed_and_still_cleaned_up(
    tmp_path: Path,
) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=ignore_stop))

    result = await rig.engine.execute(make_context(tmp_path, ["stubborn"], timeout=0.2))

    assert result.termination_reason is TerminationReason.TIMEOUT
    assert rig.client.containers == {}
    assert rig.client.running() == []


async def test_an_out_of_memory_container_is_reported_as_oom(tmp_path: Path) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=run_out_of_memory))

    result = await rig.engine.execute(make_context(tmp_path, ["hog"]))

    assert result.termination_reason is TerminationReason.OOM_KILLED
    assert result.failure is not None and result.failure["category"] == "oom"
    assert "memory" in (result.error_message or "")
    assert result.container is not None and result.container.oom_killed
    assert rig.client.containers == {}


async def test_an_operator_stop_kills_the_container_and_cleans_up(tmp_path: Path) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=run_until_stopped))
    running = await rig.engine.start(make_context(tmp_path, ["work"]))

    await running.stop("stopped by the operator")
    result = await running.wait()

    assert result.error_message == "stopped: stopped by the operator"
    assert rig.client.containers == {}
    assert "stopped" in states(result)


# -- the platform's failures ------------------------------------------------------------------


async def test_a_permanent_pull_failure_is_reported_as_image_pull_failed(tmp_path: Path) -> None:
    client = FakeDockerClient(images=())
    rig = build_rig(tmp_path, client, allowed=("python",))

    result = await rig.engine.execute(make_context(tmp_path, image="python:0.0-nope"))

    assert result.termination_reason is TerminationReason.IMAGE_PULL_FAILED
    assert result.exit_code is None and result.duration_seconds is None
    assert result.failure is not None
    assert result.failure["category"] == "image_pull"
    assert result.failure["retry"] == "do_not_retry"
    assert client.created == []
    assert states(result)[-2:] == ["cleaning", "completed"]
    assert "failed" in states(result)


async def test_a_transient_pull_failure_is_retried_until_it_works(tmp_path: Path) -> None:
    client = FakeDockerClient(images=())
    client.pull_errors = [ImagePullError("connection reset"), ImagePullError("timeout")]
    rig = build_rig(tmp_path, client)

    result = await rig.engine.execute(make_context(tmp_path, image="python:3.12"))

    assert result.success
    assert client.pulls == ["python:3.12"] * 3


async def test_a_pull_that_keeps_failing_gives_a_retryable_failure(tmp_path: Path) -> None:
    client = FakeDockerClient(images=())
    client.pull_errors = [ImagePullError("connection reset")] * 3
    rig = build_rig(tmp_path, client)

    result = await rig.engine.execute(make_context(tmp_path, image="python:3.12"))

    assert result.termination_reason is TerminationReason.IMAGE_PULL_FAILED
    assert result.failure is not None and result.failure["retry"] == "retry"


async def test_an_image_outside_the_allow_list_is_refused_before_anything_runs(
    tmp_path: Path,
) -> None:
    rig = build_rig(tmp_path)

    result = await rig.engine.execute(make_context(tmp_path, image="evil/miner:latest"))

    assert result.termination_reason is TerminationReason.START_FAILED
    assert result.failure is not None
    assert result.failure["code"] == "image_not_allowed"
    assert result.failure["retry"] == "do_not_retry"
    assert rig.client.pulls == [] and rig.client.created == []


async def test_a_command_the_runtime_cannot_exec_is_a_startup_failure_that_is_not_retried(
    tmp_path: Path,
) -> None:
    rig = build_rig(tmp_path)
    rig.client.start_error = ContainerStartError('exec: "nope": executable file not found in $PATH')

    result = await rig.engine.execute(make_context(tmp_path, ["nope"]))

    assert result.termination_reason is TerminationReason.START_FAILED
    assert result.failure is not None
    assert result.failure["category"] == "container_startup"
    assert result.failure["retry"] == "do_not_retry"
    assert rig.client.containers == {}  # the created container was removed


async def test_other_startup_errors_suggest_another_node(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    rig.client.start_error = ContainerStartError("cgroup setup failed")

    result = await rig.engine.execute(make_context(tmp_path))

    assert result.failure is not None and result.failure["retry"] == "retry_elsewhere"
    assert rig.client.containers == {}


async def test_an_unreachable_docker_is_a_node_failure(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    rig.client.unavailable = True

    result = await rig.engine.execute(make_context(tmp_path))

    assert result.termination_reason is TerminationReason.START_FAILED
    assert result.failure is not None
    assert result.failure["category"] == "node"
    assert result.failure["retry"] == "retry_elsewhere"


async def test_a_daemon_that_dies_mid_run_is_a_node_failure_and_leaves_no_state_behind(
    tmp_path: Path,
) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=run_until_stopped))
    running = await rig.engine.start(make_context(tmp_path, ["work"]))
    rig.client.unavailable = True

    result = await running.wait()

    assert result.termination_reason is TerminationReason.START_FAILED
    assert result.failure is not None and result.failure["category"] == "node"
    assert result.failure["code"] == "docker_unavailable"
    assert rig.metrics.cleanup_failure_count == 1
    # The orphan is still there; the sweep removes it once the daemon is back.
    rig.client.unavailable = False
    removed = await rig.engine.recover()
    assert removed == 1
    assert rig.client.containers == {}


async def test_a_container_that_vanishes_mid_run_is_a_node_failure(tmp_path: Path) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=run_until_stopped))
    running = await rig.engine.start(make_context(tmp_path, ["work"]))
    rig.client.containers.clear()

    result = await running.wait()

    assert result.failure is not None and result.failure["code"] == "container_vanished"


async def test_invalid_limits_are_a_startup_failure(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)

    result = await rig.engine.execute(
        make_context(tmp_path, limits=ResourceLimits(cpu_cores=1.0, memory_mib=4))
    )

    assert result.failure is not None and result.failure["code"] == "limits_invalid"


async def test_a_task_without_an_image_cannot_start(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)

    with pytest.raises(ExecutionFailure) as failure:
        await rig.engine.start(make_context(tmp_path, image=None))

    assert failure.value.code == "image_missing"


# -- logs -------------------------------------------------------------------------------------


async def test_a_large_output_is_streamed_without_loss_or_reordering(tmp_path: Path) -> None:
    rig = build_rig(tmp_path, capture_bytes=1_000_000)
    sink = CollectingSink()
    code = "for i in range(5000): print(f'line {i}')"

    result = await rig.engine.execute(make_context(tmp_path, ["python", "-c", code], sink=sink))

    assert result.success
    assert sink.text(LogStream.STDOUT) == [f"line {i}" for i in range(5000)]
    assert result.output_bytes == sum(len(f"line {i}\n") for i in range(5000))


async def test_a_broken_log_stream_is_resumed_without_loss_or_duplicates(tmp_path: Path) -> None:
    client = FakeDockerClient(behavior=exit_with(0, stdout=[f"row {i}" for i in range(60)]))
    client.stream_failures = 2
    client.stream_fail_after = 7
    rig = build_rig(tmp_path, client)
    sink = CollectingSink()

    result = await rig.engine.execute(make_context(tmp_path, ["x"], sink=sink))

    assert result.success
    assert sink.text(LogStream.STDOUT) == [f"row {i}" for i in range(60)]


async def test_a_stream_that_never_recovers_is_flagged_and_logs_are_recovered_from_the_runtime(
    tmp_path: Path,
) -> None:
    client = FakeDockerClient(behavior=exit_with(0, stdout=[f"row {i}" for i in range(20)]))
    client.stream_failures = 1000
    client.stream_fail_after = 3
    rig = build_rig(tmp_path, client)
    sink = CollectingSink()
    log = ExecutionEventLog()

    result = await rig.engine.execute(make_context(tmp_path, ["x"], sink=sink, events=log))

    assert result.success
    assert sink.text(LogStream.STDOUT) == [f"row {i}" for i in range(20)]
    assert any("recovered" in event.message for event in log.snapshot())


# -- concurrency and teardown ----------------------------------------------------------------


async def test_many_executions_in_parallel_all_finish_and_leave_nothing_behind(
    tmp_path: Path,
) -> None:
    rig = build_rig(tmp_path)
    contexts = [make_context(tmp_path, ["python", "-c", f"print({index})"]) for index in range(8)]

    results = await asyncio.gather(*(rig.engine.execute(context) for context in contexts))

    assert [result.stdout for result in results] == [f"{index}\n" for index in range(8)]
    assert rig.client.containers == {}
    assert rig.metrics.cleanup_success_count == 8
    assert rig.lifecycle.active() == []


async def test_a_cancelled_supervisor_still_removes_the_container(tmp_path: Path) -> None:
    rig = build_rig(tmp_path, FakeDockerClient(behavior=run_until_stopped))
    running = await rig.engine.start(make_context(tmp_path, ["work"]))

    running._supervisor.cancel()  # type: ignore[attr-defined]
    with pytest.raises(asyncio.CancelledError):
        await running._supervisor  # type: ignore[attr-defined]

    for _ in range(100):
        if not rig.client.containers:
            break
        await asyncio.sleep(0.02)
    assert rig.client.containers == {}
    assert rig.lifecycle.active() == []


async def test_recover_removes_only_this_agents_orphans(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    mine = rig.client.add_orphan("test-owner")
    theirs = rig.client.add_orphan("someone-else")

    removed = await rig.engine.recover()

    assert removed == 1
    assert mine.id not in rig.client.containers
    assert theirs.id in rig.client.containers
    assert rig.metrics.orphan_containers_removed == 1
