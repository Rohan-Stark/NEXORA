import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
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
from nexora_agent.communication.models import ResultRequest
from nexora_agent.execution.result import TerminationReason
from nexora_agent.services.reporting import TaskReporter
from nexora_agent.state.local_store import LocalStore, PendingDelivery

pytestmark = pytest.mark.unit

OK = Reply(200, {"task_id": str(uuid4()), "status": "running"})
DOWN = Reply(503, error_body("dependency_unavailable", "later"))
POLICY = RetryPolicy(2, base_delay=0.01, max_delay=0.03, jitter=0.0)


async def wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


def result_request(attempt: int = 1) -> ResultRequest:
    return ResultRequest(
        attempt=attempt,
        termination_reason=TerminationReason.EXITED,
        exit_code=0,
        duration_seconds=1.0,
    )


class Rig:
    def __init__(
        self, coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path, **kwargs: int
    ) -> None:
        self.coordinator = coordinator
        self.store = LocalStore(tmp_path)
        self.store.load()
        self.metrics = RuntimeMetrics()
        self.settled: list[tuple[UUID, int]] = []
        self.auth_lost = 0
        self.reporter = TaskReporter(api, self.store, self.metrics, POLICY, **kwargs)
        self.reporter.bind(
            on_settled=lambda task_id, attempt: self.settled.append((task_id, attempt)),
            on_auth_lost=self._lost,
        )

    def _lost(self) -> None:
        self.auth_lost += 1


@pytest_asyncio.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    with scripted_coordinator() as coordinator:
        api = ApiClient(coordinator.url, SecretStr(JOIN_TOKEN), connect_timeout=1.0, timeout=1.0)
        api.set_node_token(SecretStr(NODE_TOKEN))
        yield Rig(coordinator, api, tmp_path)
        await api.aclose()


async def test_started_then_result_are_delivered_in_order(rig: Rig) -> None:
    task_id = uuid4()
    rig.coordinator.on(f"/tasks/{task_id}/*", OK)
    rig.reporter.start()
    rig.reporter.report_started(task_id, 1, "local:42")
    rig.reporter.report_result(task_id, 1, result_request())
    assert rig.reporter.has_pending(task_id, 1)
    assert await rig.reporter.drain(5)
    assert [r.path.rsplit("/", 1)[1] for r in rig.coordinator.requests] == ["started", "result"]
    assert rig.settled == [(task_id, 1)]  # only a result settles a task
    assert not rig.reporter.has_pending(task_id, 1)
    await rig.reporter.stop(1)


async def test_outage_keeps_reports_persists_them_and_retries_with_backoff(rig: Rig) -> None:
    task_id = uuid4()
    rig.coordinator.on(f"/tasks/{task_id}/result", DOWN, DOWN, DOWN, DOWN, OK)
    rig.reporter.start()
    rig.reporter.report_result(task_id, 1, result_request())
    await wait_until(lambda: rig.metrics.retry_count >= 1)
    await wait_until(
        lambda: (
            rig.store.path.exists()
            and any(
                item["attempts"] >= 1
                for item in json.loads(rig.store.path.read_text(encoding="utf-8"))[
                    "pending_deliveries"
                ]
            )
        )
    )
    assert rig.settled == []
    saved = json.loads(rig.store.path.read_text(encoding="utf-8"))["pending_deliveries"][0]
    assert saved["task_id"] == str(task_id)
    assert saved["attempts"] >= 1
    assert await rig.reporter.drain(5)
    assert rig.settled == [(task_id, 1)]
    assert json.loads(rig.store.path.read_text(encoding="utf-8"))["pending_deliveries"] == []
    await rig.reporter.stop(1)


@pytest.mark.parametrize("status", [404, 409, 422, 403])
async def test_a_refused_report_is_dropped_and_settled(rig: Rig, status: int) -> None:
    task_id = uuid4()
    rig.coordinator.on(f"/tasks/{task_id}/result", Reply(status, error_body("refused", "no")))
    rig.reporter.start()
    rig.reporter.report_result(task_id, 1, result_request())
    assert await rig.reporter.drain(5)
    assert rig.metrics.deliveries_dropped_count == 1
    assert rig.settled == [(task_id, 1)]
    assert len(rig.coordinator.requests) == 1
    await rig.reporter.stop(1)


async def test_rejected_credentials_signal_reregistration_and_keep_the_report(rig: Rig) -> None:
    task_id = uuid4()
    rig.coordinator.on(
        f"/tasks/{task_id}/result", Reply(401, error_body("invalid_token", "rotated")), OK
    )
    rig.reporter.start()
    rig.reporter.report_result(task_id, 1, result_request())
    assert await rig.reporter.drain(5)
    assert rig.auth_lost == 1
    assert rig.settled == [(task_id, 1)]
    assert rig.metrics.deliveries_dropped_count == 0
    await rig.reporter.stop(1)


async def test_the_queue_is_bounded_and_overflow_is_counted(tmp_path: Path) -> None:
    with scripted_coordinator() as coordinator:
        api = ApiClient(coordinator.url, SecretStr(JOIN_TOKEN), connect_timeout=1.0, timeout=1.0)
        api.set_node_token(SecretStr(NODE_TOKEN))
        rig = Rig(coordinator, api, tmp_path, max_entries=2)
        ids = [uuid4() for _ in range(4)]
        for _index, task_id in enumerate(ids):
            rig.reporter.report_result(task_id, 1, result_request())
        assert rig.reporter.pending_count == 2
        assert rig.metrics.deliveries_dropped_count == 2
        assert [s[0] for s in rig.settled] == ids[:2]
        await api.aclose()


async def test_discard_forgets_only_the_given_attempt(rig: Rig) -> None:
    keep, drop = uuid4(), uuid4()
    rig.reporter.report_result(keep, 1, result_request())
    rig.reporter.report_started(drop, 1, "local:1")
    rig.reporter.report_result(drop, 1, result_request())
    rig.reporter.report_result(drop, 2, result_request(2))
    assert rig.reporter.discard(drop, 1) == 2
    assert rig.reporter.discard(drop, 1) == 0
    assert rig.reporter.pending_count == 2
    assert rig.reporter.has_pending(drop, 2)


async def test_reports_from_a_previous_run_are_restored_and_delivered(
    rig: Rig, tmp_path: Path
) -> None:
    task_id = uuid4()
    rig.store.state.pending_deliveries = [
        PendingDelivery(
            kind="result",
            task_id=task_id,
            attempt=1,
            payload=result_request().to_payload(),
            created_at=datetime.now(UTC),
            attempts=4,
        )
    ]
    rig.coordinator.on(f"/tasks/{task_id}/result", OK)
    assert rig.reporter.restore() == 1
    rig.reporter.start()
    assert await rig.reporter.drain(5)
    assert rig.settled == [(task_id, 1)]
    assert json.loads(rig.store.path.read_text(encoding="utf-8"))["pending_deliveries"] == []
    await rig.reporter.stop(1)


async def test_stop_persists_what_could_not_be_delivered(rig: Rig) -> None:
    task_id = uuid4()
    rig.coordinator.on(f"/tasks/{task_id}/result", DOWN)
    rig.reporter.start()
    rig.reporter.report_result(task_id, 1, result_request())
    await rig.reporter.stop(0.3)
    saved = json.loads(rig.store.path.read_text(encoding="utf-8"))["pending_deliveries"]
    assert [item["task_id"] for item in saved] == [str(task_id)]
    assert rig.reporter.pending_count == 1
