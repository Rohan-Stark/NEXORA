import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from docker_fake import FakeContainer, FakeDockerClient, exit_with, run_until_stopped
from docker_support import CollectingSink, build_rig, make_context

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.execution.docker.errors import DockerUnavailable
from nexora_agent.execution.execution_event import MAX_EVENTS, EventKind, ExecutionEventLog
from nexora_agent.execution.failures import (
    FailureCategory,
    RetryDecision,
    structured_error,
)
from nexora_agent.execution.log_capture import LogCapture
from nexora_agent.execution.output import MAX_LINE_CHARS, LineAssembler, TailBuffer, split_line
from nexora_agent.execution.result import (
    ExecutionResult,
    TerminationReason,
    clip_message,
    normalize_exit_code,
)
from nexora_agent.execution.result_collector import ExecutionResultCollector
from nexora_agent.logging.records import LogStream

pytestmark = pytest.mark.unit

BASE = datetime(2026, 1, 1, tzinfo=UTC)


# -- output helpers ---------------------------------------------------------------------------


def test_the_tail_keeps_the_most_recent_output_and_says_so() -> None:
    tail = TailBuffer(10)
    for index in range(10):
        tail.append(f"line{index}\n")

    assert tail.truncated and tail.text.endswith("line9\n") and len(tail.text.encode()) <= 10


def test_a_single_oversized_chunk_is_cut_from_the_front() -> None:
    tail = TailBuffer(8)
    tail.append("abcdefghijklmnop")
    assert tail.text == "ijklmnop" and tail.truncated


def test_a_zero_limit_captures_nothing_but_notes_the_loss() -> None:
    tail = TailBuffer(0)
    tail.append("something")
    assert tail.text == "" and tail.truncated
    quiet = TailBuffer(0)
    quiet.append("")
    assert not quiet.truncated


def test_lines_are_assembled_across_chunks_and_characters() -> None:
    assembler = LineAssembler()
    euro = "€".encode()

    assert assembler.feed(b"par") == []
    assert assembler.feed(b"tial\r\nnext " + euro[:1]) == ["partial"]
    assert assembler.feed(euro[1:] + b"\nlast") == ["next €"]
    assert assembler.feed(b"", final=True) == ["last"]


def test_a_very_long_line_is_cut_into_pieces() -> None:
    assembler = LineAssembler()
    pieces = assembler.feed(b"x" * (MAX_LINE_CHARS * 2 + 5))  # no newline yet: pending is capped
    assert [len(line) for line in pieces] == [MAX_LINE_CHARS, MAX_LINE_CHARS]
    assert [len(line) for line in assembler.feed(b"", final=True)] == [5]
    assert list(split_line("")) == [""]
    assert [len(p) for p in split_line("y" * (MAX_LINE_CHARS + 1))] == [MAX_LINE_CHARS, 1]


# -- log capture ------------------------------------------------------------------------------


async def started(client: FakeDockerClient, behavior=None) -> FakeContainer:  # type: ignore[no-untyped-def]
    if behavior is not None:
        client.behavior = behavior
    rig = build_rig(Path("."), client)
    spec = rig.builder.build(make_context(Path(".")), image="python:3.12-alpine")
    container_id = await client.create_container(spec)
    await client.start_container(container_id)
    return client.containers[container_id]


def capture_for(client: FakeDockerClient, container: FakeContainer, sink=None, **kwargs):  # type: ignore[no-untyped-def]
    async def instant(seconds: float) -> None:
        await asyncio.sleep(0)

    return LogCapture(client, container.id, sink=sink, sleep=instant, **kwargs)


async def test_both_streams_are_followed_to_the_end() -> None:
    client = FakeDockerClient()
    container = await started(client, exit_with(0, stdout=["a", "b"], stderr=["x"]))
    sink = CollectingSink()
    capture = capture_for(client, container, sink)

    capture.start()
    assert await capture.drain(5) and capture.complete

    assert sink.text(LogStream.STDOUT) == ["a", "b"] and sink.text(LogStream.STDERR) == ["x"]
    assert (capture.stdout, capture.stderr) == ("a\nb\n", "x\n")
    assert capture.lines == 3 and capture.output_bytes == 6


async def test_partial_lines_and_split_characters_are_joined() -> None:
    client = FakeDockerClient()
    container = await started(client, exit_with(0))
    euro = "€".encode()
    container.frames += [
        ("stdout", BASE + timedelta(microseconds=1), b"par"),
        ("stdout", BASE + timedelta(microseconds=2), b"tial\n" + euro[:2]),
        ("stdout", BASE + timedelta(microseconds=3), euro[2:] + b"\n"),
    ]
    sink = CollectingSink()
    capture = capture_for(client, container, sink)

    capture.start()
    await capture.drain(5)

    assert sink.text(LogStream.STDOUT) == ["partial", "€"]


async def test_a_resumed_stream_skips_frames_at_the_same_instant_that_were_already_forwarded() -> (
    None
):
    client = FakeDockerClient()
    container = await started(client, exit_with(0))
    same = BASE + timedelta(seconds=5)
    container.frames += [
        ("stdout", same, b"one\n"),
        ("stdout", same, b"two\n"),
        ("stdout", same, b"three\n"),
        ("stdout", same + timedelta(seconds=1), b"four\n"),
    ]
    client.stream_failures = 1
    client.stream_fail_after = 2
    sink = CollectingSink()
    capture = capture_for(client, container, sink)

    capture.start()
    await capture.drain(5)

    assert sink.text(LogStream.STDOUT) == ["one", "two", "three", "four"]
    assert capture.reconnects == 1 and capture.complete


async def test_a_stream_that_keeps_breaking_is_flagged_then_recovered_from_stored_logs() -> None:
    client = FakeDockerClient()
    container = await started(client, exit_with(0, stdout=[f"r{i}" for i in range(10)]))
    client.stream_failures = 100
    client.stream_fail_after = 2
    events = ExecutionEventLog()
    sink = CollectingSink()
    capture = capture_for(client, container, sink, events=events, max_reconnects=2)

    capture.start()
    assert not await capture.drain(5)
    assert "stdout" in capture.incomplete and not capture.complete
    added = await capture.recover()

    assert added > 0 and capture.complete
    assert sink.text(LogStream.STDOUT) == [f"r{i}" for i in range(10)]
    assert any("lost" in event.message for event in events.snapshot())


async def test_recovery_failing_leaves_the_stream_flagged() -> None:
    client = FakeDockerClient()
    container = await started(client, exit_with(0, stdout=["a"]))
    client.stream_failures = 100
    client.stream_fail_after = 0
    events = ExecutionEventLog()
    capture = capture_for(client, container, None, events=events, max_reconnects=1)
    capture.start()
    await capture.drain(5)
    client.unavailable = True

    assert await capture.recover() == 0

    assert not capture.complete
    assert any("could not recover" in event.message for event in events.snapshot())


async def test_a_container_whose_output_never_ends_is_given_up_on_after_the_drain_timeout() -> None:
    client = FakeDockerClient()
    container = await started(client, run_until_stopped)
    capture = capture_for(client, container, CollectingSink())
    capture.start()

    assert not await capture.drain(0.1)

    assert capture.incomplete == {"stdout", "stderr"}
    await client.stop_container(container.id, 1)


async def test_draining_without_starting_is_a_no_op() -> None:
    client = FakeDockerClient()
    container = await started(client, exit_with(0))
    assert await capture_for(client, container).drain(0.1) is True


async def test_a_failing_sink_never_breaks_the_capture() -> None:
    class Broken:
        def write(self, stream: LogStream, text: str) -> None:
            raise RuntimeError("sink exploded")

    client = FakeDockerClient()
    container = await started(client, exit_with(0, stdout=["a", "b"]))
    capture = capture_for(client, container, Broken())

    capture.start()
    await capture.drain(5)

    assert capture.complete and capture.stdout == "a\nb\n"


async def test_the_captured_tail_is_bounded_but_every_line_is_forwarded() -> None:
    client = FakeDockerClient()
    container = await started(client, exit_with(0, stdout=[f"line {i:03d}" for i in range(100)]))
    sink = CollectingSink()
    capture = capture_for(client, container, sink, capture_bytes=50)

    capture.start()
    await capture.drain(5)

    assert len(sink.text(LogStream.STDOUT)) == 100
    assert capture.stdout_truncated and len(capture.stdout.encode()) <= 50
    assert capture.stdout.endswith("line 099\n") and not capture.stderr_truncated


async def test_a_very_long_line_is_forwarded_in_bounded_pieces() -> None:
    client = FakeDockerClient()
    container = await started(client, exit_with(0, stdout=["z" * 20_000]))
    sink = CollectingSink()
    capture = capture_for(client, container, sink)

    capture.start()
    await capture.drain(5)

    assert [len(text) for text in sink.text(LogStream.STDOUT)] == [8192, 8192, 3616]


# -- result collection ------------------------------------------------------------------------


def record_for(rig, tmp_path: Path, **overrides):  # type: ignore[no-untyped-def]
    record = rig.lifecycle.register(make_context(tmp_path, timeout=60), "python:3.12")
    record.container_id = "c" * 64
    record.started_at = BASE
    record.started_monotonic = __import__("time").monotonic() - 2
    for key, value in overrides.items():
        setattr(record, key, value)
    return record


async def info_for(client: FakeDockerClient, code: int, *, oom: bool = False):  # type: ignore[no-untyped-def]
    container = await started(client, exit_with(code))
    await client.wait_container(container.id, 5)
    container.oom = oom
    info = await client.inspect_container(container.id)
    assert info is not None
    return info


async def test_a_clean_exit_is_a_success_without_failure_info(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    info = await info_for(rig.client, 0)

    result = rig.collector.collect(
        record_for(rig, tmp_path), info, None, limits={"memory_mib": 512}
    )

    assert result.success and result.failure is None and result.error_message is None
    assert result.duration_seconds is not None and result.duration_seconds >= 2
    assert result.container is not None and result.container.limits == {"memory_mib": 512}


async def test_each_outcome_gets_the_right_reason_and_category(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)

    def collect(**record_changes: object):  # type: ignore[no-untyped-def]
        return record_changes

    nonzero = rig.collector.collect(record_for(rig, tmp_path), await info_for(rig.client, 2), None)
    assert (nonzero.termination_reason, nonzero.exit_code) == (TerminationReason.EXITED, 2)
    assert nonzero.failure is not None and nonzero.failure["category"] == "execution"

    timeout = rig.collector.collect(
        record_for(rig, tmp_path, timed_out=True), await info_for(rig.client, 137), None
    )
    assert timeout.termination_reason is TerminationReason.TIMEOUT and timeout.exit_code is None
    assert timeout.failure is not None and timeout.failure["category"] == "timeout"

    oom = rig.collector.collect(
        record_for(rig, tmp_path),
        await info_for(rig.client, 137, oom=True),
        None,
        limits={"memory_mib": 64},
    )
    assert oom.termination_reason is TerminationReason.OOM_KILLED
    assert "64 MiB" in (oom.error_message or "")
    assert oom.container is not None and oom.container.oom_killed

    stopped = rig.collector.collect(
        record_for(rig, tmp_path, stop_reason="operator"), await info_for(rig.client, 137), None
    )
    assert stopped.error_message == "stopped: operator"
    assert stopped.failure is not None and stopped.failure["code"] == "stopped"
    assert collect() == {}


async def test_a_node_failure_overrides_whatever_the_container_reported(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    error = structured_error(FailureCategory.NODE, "docker_unavailable", "daemon gone")

    result = rig.collector.collect(record_for(rig, tmp_path), None, None, node_error=error)

    assert result.termination_reason is TerminationReason.START_FAILED
    assert result.exit_code is None and result.error_message == "daemon gone"
    assert result.failure is not None and result.failure["retry"] == "retry_elsewhere"


async def test_output_and_metadata_come_from_the_capture_and_the_record(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    container = await started(rig.client, exit_with(0, stdout=["hello"], stderr=["warn"]))
    capture = capture_for(rig.client, container)
    capture.start()
    await capture.drain(5)
    info = await rig.client.inspect_container(container.id)
    record = record_for(
        rig,
        tmp_path,
        peak_memory_bytes=300 * 1024 * 1024,
        pull_seconds=1.5,
        start_seconds=0.2,
        image_id="sha256:abc",
    )

    result = rig.collector.collect(record, info, capture)

    assert (result.stdout, result.stderr, result.output_bytes) == ("hello\n", "warn\n", 11)
    assert result.container is not None
    assert result.container.peak_memory_mib == 300.0
    assert (result.container.pull_seconds, result.container.start_seconds) == (1.5, 0.2)
    assert result.container.image_id == "sha256:abc"
    assert result.container.lifecycle[0]["state"] == "created"


async def test_a_run_that_never_started_has_no_duration(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    record = rig.lifecycle.register(make_context(tmp_path), "python:3.12")
    error = structured_error(FailureCategory.IMAGE_PULL, "image_pull_failed", "nope")

    result = rig.collector.collect_failure(record, error)

    assert result.termination_reason is TerminationReason.IMAGE_PULL_FAILED
    assert result.duration_seconds is None and result.exit_code is None
    assert result.container is not None and result.container.container_id is None


async def test_the_archive_keeps_only_the_newest_results(tmp_path: Path) -> None:
    rig = build_rig(tmp_path)
    paths = []
    for _ in range(8):
        record = record_for(rig, tmp_path)
        result = rig.collector.collect(record, await info_for(rig.client, 0), None)
        paths.append(await rig.collector.archive(record, result))

    assert all(path is not None and path.name.endswith("-1.json") for path in paths)
    assert len(list(rig.archive_dir.glob("*.json"))) == 5


async def test_archiving_is_skipped_without_a_directory_and_survives_disk_errors(
    tmp_path: Path,
) -> None:
    rig = build_rig(tmp_path)
    record = record_for(rig, tmp_path)
    result = ExecutionResult(termination_reason=TerminationReason.EXITED, exit_code=0)

    assert await ExecutionResultCollector(None).archive(record, result) is None
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x")
    assert await ExecutionResultCollector(blocker / "inside").archive(record, result) is None


# -- failures, events, metrics, results -------------------------------------------------------


@pytest.mark.parametrize(
    ("category", "retry", "reason"),
    [
        (FailureCategory.IMAGE_PULL, RetryDecision.RETRY, TerminationReason.IMAGE_PULL_FAILED),
        (
            FailureCategory.CONTAINER_STARTUP,
            RetryDecision.RETRY_ELSEWHERE,
            TerminationReason.START_FAILED,
        ),
        (FailureCategory.EXECUTION, RetryDecision.DO_NOT_RETRY, TerminationReason.EXITED),
        (FailureCategory.TIMEOUT, RetryDecision.DO_NOT_RETRY, TerminationReason.TIMEOUT),
        (FailureCategory.OOM, RetryDecision.DO_NOT_RETRY, TerminationReason.OOM_KILLED),
        (FailureCategory.NODE, RetryDecision.RETRY_ELSEWHERE, TerminationReason.START_FAILED),
        (FailureCategory.COMMUNICATION, RetryDecision.RETRY, None),
    ],
)
def test_every_failure_category_has_advice_a_retry_decision_and_a_reason(
    category: FailureCategory, retry: RetryDecision, reason: TerminationReason | None
) -> None:
    error = structured_error(category, "some_code", "it failed", extra=1)

    assert error.retry is retry and error.termination_reason is reason
    assert error.recommendation and error.retryable is (retry is not RetryDecision.DO_NOT_RETRY)
    document = error.to_json()
    assert document["category"] == category.value and document["detail"] == {"extra": 1}


def test_the_defaults_can_be_overridden() -> None:
    error = structured_error(
        FailureCategory.TIMEOUT,
        "t",
        "m",
        retry=RetryDecision.RETRY,
        recommendation="use a longer timeout",
    )
    assert error.retryable and error.recommendation == "use a longer timeout"
    assert "detail" not in error.to_json()


def test_the_event_log_is_bounded_and_notifies_listeners() -> None:
    seen: list[str] = []
    log = ExecutionEventLog(lambda event: seen.append(event.message))
    for index in range(MAX_EVENTS + 5):
        log.emit(EventKind.STATE, f"e{index}", step=index)

    assert len(log.snapshot()) == MAX_EVENTS and log.dropped == 5
    assert len(seen) == MAX_EVENTS + 5
    assert log.to_json()[-1]["data"] == {"step": MAX_EVENTS + 4}
    assert log.snapshot()[0].message == "e5"


def test_a_broken_listener_cannot_break_an_execution() -> None:
    log = ExecutionEventLog(lambda event: 1 / 0)
    other: list[str] = []
    log.add_listener(lambda event: other.append(event.kind.value))

    log.emit(EventKind.CLEANUP, "done")

    assert other == ["cleanup"]


def test_duration_and_execution_metrics_are_aggregated() -> None:
    metrics = RuntimeMetrics()
    metrics.record_execution(success=True, timed_out=False, duration_seconds=1.0)
    metrics.record_execution(success=False, timed_out=True, duration_seconds=3.0)
    metrics.record_execution(success=False, timed_out=False, duration_seconds=None)
    metrics.observe("container_start_time", 0.4)

    snapshot = metrics.snapshot()
    assert snapshot["task_execution_total"] == 3 and snapshot["task_execution_count"] == 3
    assert snapshot["task_execution_success"] == 1 and snapshot["task_execution_failure"] == 2
    assert snapshot["execution_timeout_count"] == 1
    assert snapshot["durations"]["execution_duration"] == {
        "count": 2, "avg_seconds": 2.0, "max_seconds": 3.0, "last_seconds": 3.0, "sum_seconds": 4.0,
    }  # fmt: skip
    assert snapshot["durations"]["container_start_time"]["count"] == 1
    assert snapshot["durations"]["container_pull_time"]["count"] == 0
    for name in (
        "log_delivery_failures", "result_delivery_failures", "cleanup_success_count", "orphan_containers_removed",
    ):  # fmt: skip
        assert snapshot[name] == 0


def test_unknown_metrics_are_refused() -> None:
    metrics = RuntimeMetrics()
    with pytest.raises(AttributeError):
        metrics.increment("nope")
    with pytest.raises(AttributeError):
        metrics.increment("durations")
    with pytest.raises(AttributeError):
        metrics.observe("nope", 1.0)


def test_result_helpers() -> None:
    assert normalize_exit_code(4294967295) == -1 and normalize_exit_code(7) == 7
    assert clip_message("é" * 3000).encode().__len__() <= 2048
    failure = ExecutionResult.start_failure("no", TerminationReason.IMAGE_PULL_FAILED)
    assert failure.termination_reason is TerminationReason.IMAGE_PULL_FAILED and not failure.success
    assert ExecutionResult.start_failure("no").termination_reason is TerminationReason.START_FAILED


async def test_unreachable_daemon_error_type_is_retryable() -> None:
    assert DockerUnavailable("x").retryable
