import asyncio
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from agent_support import (
    JOIN_TOKEN,
    NODE_TOKEN,
    Reply,
    ScriptedCoordinator,
    error_body,
    scripted_coordinator,
)
from pydantic import SecretStr

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryPolicy
from nexora_agent.communication import ApiClient
from nexora_agent.logging import LogLevel, LogStream
from nexora_agent.logging.streamer import LogLimits, LogStreamer, split_message
from nexora_agent.state.local_store import LocalStore

pytestmark = pytest.mark.unit

OK = Reply(200, {"accepted": 1, "duplicates": 0, "dropped": 0, "truncated": False})
DOWN = Reply(503, error_body("dependency_unavailable", "later"))


async def wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


@pytest.fixture
def coordinator() -> ScriptedCoordinator:
    with scripted_coordinator() as server:
        yield server


@pytest_asyncio.fixture
async def api(coordinator: ScriptedCoordinator) -> AsyncIterator[ApiClient]:
    client = ApiClient(coordinator.url, SecretStr(JOIN_TOKEN), connect_timeout=1.0, timeout=1.0)
    client.set_node_token(SecretStr(NODE_TOKEN))
    yield client
    await client.aclose()


def make_streamer(
    api: ApiClient, tmp_path: Path, **kwargs: object
) -> tuple[LogStreamer, RuntimeMetrics, LocalStore]:
    store = LocalStore(tmp_path)
    store.load()
    metrics = RuntimeMetrics()
    policy = RetryPolicy(None, base_delay=0.05, max_delay=0.1, jitter=0.0)
    streamer = LogStreamer(api, store, metrics, policy, flush_interval=0.05, **kwargs)  # type: ignore[arg-type]
    return streamer, metrics, store


def entries_of(coordinator: ScriptedCoordinator, task_id: UUID) -> list[list[dict[str, object]]]:
    return [r.body["entries"] for r in coordinator.requests_to(f"/tasks/{task_id}/logs")]


async def test_output_is_batched_in_order_with_levels_and_streams(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, metrics, _ = make_streamer(api, tmp_path)
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", OK)
    sink = streamer.sink_for(task_id, 1)
    sink.write(LogStream.STDOUT, "out-line")
    sink.write(LogStream.STDERR, "err-line")
    sink.system(LogLevel.ERROR, "agent says no")
    assert streamer.pending_count == 3
    assert await streamer.flush(task_id)
    ((batch,),) = [entries_of(coordinator, task_id)]
    assert [e["seq"] for e in batch] == [0, 1, 2]
    assert [(e["level"], e["stream"]) for e in batch] == [
        ("info", "stdout"),
        ("warning", "stderr"),
        ("error", "system"),
    ]
    assert coordinator.requests[0].body["attempt"] == 1
    assert streamer.pending_count == 0
    assert metrics.logs_sent_count == 1  # the coordinator counted one accepted entry in the reply


async def test_batches_respect_the_entry_and_byte_limits(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, _, _ = make_streamer(
        api, tmp_path, limits=LogLimits(max_entries=3, max_batch_bytes=1300)
    )
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", OK)
    for index in range(7):
        streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, f"line {index}")
    await streamer.flush()
    sizes = [len(batch) for batch in entries_of(coordinator, task_id)]
    assert sizes == [3, 3, 1]

    heavy = uuid4()
    coordinator.on(f"/tasks/{heavy}/logs", OK)
    for _ in range(4):
        streamer.emit(heavy, 1, LogLevel.INFO, LogStream.STDOUT, "x" * 400)
    await streamer.flush()
    assert [len(b) for b in entries_of(coordinator, heavy)] == [2, 2]


def test_long_messages_split_on_character_boundaries() -> None:
    message = "é" * 50  # 100 bytes
    chunks = list(split_message(message, 21))
    assert "".join(chunks) == message
    assert all(len(c.encode()) <= 21 for c in chunks)
    assert list(split_message("short", 100)) == ["short"]
    emoji = "😀" * 10
    assert "".join(split_message(emoji, 5)) == emoji


async def test_oversized_messages_become_sequential_entries(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, _, _ = make_streamer(api, tmp_path, limits=LogLimits(max_message_bytes=10))
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", OK)
    streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "0123456789abcdefghij")
    await streamer.flush()
    ((batch,),) = [entries_of(coordinator, task_id)]
    assert [e["message"] for e in batch] == ["0123456789", "abcdefghij"]
    assert [e["seq"] for e in batch] == [0, 1]


async def test_logs_are_kept_while_the_coordinator_is_unavailable_and_resent_unchanged(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, metrics, _ = make_streamer(api, tmp_path)
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", DOWN, DOWN, OK)
    for index in range(3):
        streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, f"line {index}")
    assert not await streamer.flush(task_id)
    assert not await streamer.flush(task_id)
    assert streamer.pending_count == 3
    assert metrics.retry_count == 2
    assert await streamer.flush(task_id)
    first, second, third = entries_of(coordinator, task_id)
    assert first == second == third
    assert [e["seq"] for e in third] == [0, 1, 2]
    assert streamer.pending_count == 0


async def test_background_loop_retries_with_backoff_until_delivered(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, metrics, _ = make_streamer(api, tmp_path)
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", DOWN, DOWN, DOWN, OK)
    streamer.start()
    streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "survive the outage")
    await wait_until(lambda: len(coordinator.requests_to(f"/tasks/{task_id}/logs")) >= 4)
    await wait_until(lambda: streamer.pending_count == 0)
    await streamer.stop(2.0)
    assert metrics.retry_count == 3
    gaps = [
        later.at - earlier.at
        for earlier, later in zip(coordinator.requests, coordinator.requests[1:], strict=False)
    ]
    assert all(gap >= 0.04 for gap in gaps)


async def test_undelivered_logs_survive_a_restart_through_the_local_store(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", DOWN)
    streamer, _, _store = make_streamer(api, tmp_path)
    streamer.emit(task_id, 2, LogLevel.INFO, LogStream.STDOUT, "keep me")
    streamer.emit(task_id, 2, LogLevel.WARNING, LogStream.STDERR, "and me")
    await streamer.stop(0.5)
    saved = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["pending_logs"]
    assert len(saved) == 1
    assert saved[0]["attempt"] == 2
    assert [e["message"] for e in saved[0]["entries"]] == ["keep me", "and me"]

    coordinator.on(f"/tasks/{task_id}/logs", OK)
    reborn, metrics, store2 = make_streamer(api, tmp_path)
    store2.load()
    assert reborn.restore() == 2
    assert reborn.pending_count == 2
    assert await reborn.flush()
    delivered = entries_of(coordinator, task_id)[-1]
    assert [e["seq"] for e in delivered] == [0, 1]
    assert metrics.logs_sent_count == 1
    assert store2.state.pending_logs == []


async def test_new_output_after_a_restore_continues_the_sequence(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", DOWN)
    first, _, _ = make_streamer(api, tmp_path)
    first.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "a")
    await first.stop(0.2)
    coordinator.on(f"/tasks/{task_id}/logs", OK)
    second, _, store = make_streamer(api, tmp_path)
    store.load()
    second.restore()
    second.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "b")
    await second.flush()
    seqs = [e["seq"] for batch in entries_of(coordinator, task_id)[-2:] for e in batch]
    assert seqs == [0, 1]


async def test_permanent_rejection_drops_the_batch_and_counts_it(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, metrics, _ = make_streamer(api, tmp_path)
    task_id = uuid4()
    coordinator.on(
        f"/tasks/{task_id}/logs", Reply(409, error_body("invalid_state", "task finished"))
    )
    streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "too late")
    assert await streamer.flush(task_id)
    assert metrics.logs_dropped_count == 1
    assert streamer.pending_count == 0
    assert len(coordinator.requests_to(f"/tasks/{task_id}/logs")) == 1


async def test_payload_too_large_is_split_and_delivered_in_order(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, metrics, _ = make_streamer(api, tmp_path)
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", Reply(413, error_body("payload_too_large", "big")), OK)
    for index in range(4):
        streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, f"l{index}")
    assert await streamer.flush(task_id)
    batches = entries_of(coordinator, task_id)
    assert [len(b) for b in batches] == [4, 2, 2]
    assert [e["seq"] for b in batches[1:] for e in b] == [0, 1, 2, 3]
    assert metrics.logs_dropped_count == 0


async def test_a_single_entry_that_is_too_large_is_dropped(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, metrics, _ = make_streamer(api, tmp_path)
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", Reply(413, error_body("payload_too_large", "big")))
    streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "x")
    assert await streamer.flush(task_id)
    assert metrics.logs_dropped_count == 1


async def test_coordinator_side_drops_are_counted(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, metrics, _ = make_streamer(api, tmp_path)
    task_id = uuid4()
    coordinator.on(
        f"/tasks/{task_id}/logs",
        Reply(200, {"accepted": 1, "duplicates": 2, "dropped": 4, "truncated": True}),
    )
    streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "x")
    await streamer.flush()
    assert (metrics.logs_sent_count, metrics.logs_dropped_count) == (3, 4)


async def test_rejected_credentials_keep_the_logs_and_signal_the_runtime(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, _, _ = make_streamer(api, tmp_path)
    signalled: list[bool] = []
    streamer.bind_auth_lost(lambda: signalled.append(True))
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", Reply(401, error_body("invalid_token", "rotated")))
    streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "keep")
    assert not await streamer.flush(task_id)
    assert signalled == [True]
    assert streamer.pending_count == 1


async def test_pending_entries_are_capped_and_the_oldest_are_dropped(
    api: ApiClient, tmp_path: Path
) -> None:
    streamer, metrics, _ = make_streamer(api, tmp_path, max_pending_entries=5)
    task_id = uuid4()
    for index in range(10):
        streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, f"line {index}")
    assert streamer.pending_count == 5
    assert metrics.logs_dropped_count == 5


async def test_overflow_drops_from_queued_batches_before_the_buffer(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, metrics, _ = make_streamer(
        api, tmp_path, max_pending_entries=6, limits=LogLimits(max_entries=2)
    )
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", DOWN)
    for index in range(4):
        streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, f"q{index}")
    await streamer.flush(task_id)  # cuts two batches of two, both stay queued
    for index in range(4):
        streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, f"b{index}")
    assert streamer.pending_count <= 6
    assert metrics.logs_dropped_count >= 2


async def test_flush_timeout_returns_false_instead_of_hanging(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, _, _ = make_streamer(api, tmp_path)
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", Reply(200, {}, delay=1.0))
    streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "x")
    assert not await streamer.flush(task_id, timeout_seconds=0.1)


async def test_closed_channels_are_released_once_drained(
    coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path
) -> None:
    streamer, _, _ = make_streamer(api, tmp_path)
    task_id = uuid4()
    coordinator.on(f"/tasks/{task_id}/logs", OK)
    streamer.start()
    streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "x")
    streamer.close_task(task_id, 1)
    streamer.close_task(uuid4(), 9)  # unknown channels are ignored
    await wait_until(lambda: streamer.pending_count == 0)
    await streamer.stop(1.0)
    streamer.emit(task_id, 1, LogLevel.INFO, LogStream.STDOUT, "reopened")
    assert streamer.pending_count == 1
