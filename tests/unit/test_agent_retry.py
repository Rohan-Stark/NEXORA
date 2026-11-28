import random

import pytest

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryEvent, RetryPolicy, retry_async
from nexora_agent.exceptions import ApiError, CoordinatorUnavailable

pytestmark = pytest.mark.unit


class Sleeper:
    """Records requested delays and returns at once; the retry logic is what is under test."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def test_delay_grows_exponentially_and_is_capped() -> None:
    policy = RetryPolicy(10, base_delay=1.0, max_delay=8.0, jitter=0.0)
    assert [policy.delay(n) for n in range(1, 7)] == [1.0, 2.0, 4.0, 8.0, 8.0, 8.0]


def test_jitter_only_shortens_within_the_fraction() -> None:
    policy = RetryPolicy(5, base_delay=4.0, max_delay=4.0, jitter=0.25)
    rng = random.Random(7)  # noqa: S311 - deterministic test input
    delays = [policy.delay(1, rng) for _ in range(200)]
    assert all(3.0 <= delay <= 4.0 for delay in delays)
    assert len(set(delays)) > 50


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_attempts": 0, "base_delay": 1, "max_delay": 2},
        {"max_attempts": 1, "base_delay": 0, "max_delay": 2},
        {"max_attempts": 1, "base_delay": 3, "max_delay": 2},
        {"max_attempts": 1, "base_delay": 1, "max_delay": 2, "multiplier": 0.5},
        {"max_attempts": 1, "base_delay": 1, "max_delay": 2, "jitter": 2},
    ],
)
def test_invalid_policies_are_rejected(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="must"):
        RetryPolicy(**kwargs)  # type: ignore[arg-type]


async def test_returns_after_transient_failures_and_reports_each_retry() -> None:
    calls = 0
    sleeper = Sleeper()
    events: list[RetryEvent] = []

    async def operation() -> str:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise CoordinatorUnavailable("down")
        return "ok"

    policy = RetryPolicy(5, base_delay=0.5, max_delay=4.0, jitter=0.0)
    result = await retry_async(operation, policy, name="op", on_retry=events.append, sleep=sleeper)
    assert result == "ok"
    assert sleeper.delays == [0.5, 1.0]
    assert [(event.operation, event.attempt) for event in events] == [("op", 1), ("op", 2)]


async def test_attempt_limit_re_raises_the_last_error() -> None:
    sleeper = Sleeper()
    calls = 0

    async def operation() -> None:
        nonlocal calls
        calls += 1
        raise CoordinatorUnavailable(f"down {calls}")

    policy = RetryPolicy(3, base_delay=0.1, max_delay=1.0, jitter=0.0)
    with pytest.raises(CoordinatorUnavailable, match="down 3"):
        await retry_async(operation, policy, name="op", sleep=sleeper)
    assert calls == 3
    assert len(sleeper.delays) == 2


async def test_non_retryable_errors_are_raised_immediately() -> None:
    calls = 0

    async def operation() -> None:
        nonlocal calls
        calls += 1
        raise ApiError("no", status_code=422)

    with pytest.raises(ApiError):
        await retry_async(operation, RetryPolicy(5, 0.1, 1.0), name="op", sleep=Sleeper())
    assert calls == 1


async def test_foreign_exceptions_are_not_retried() -> None:
    async def operation() -> None:
        raise KeyError("bug")

    with pytest.raises(KeyError):
        await retry_async(operation, RetryPolicy(5, 0.1, 1.0), name="op", sleep=Sleeper())


async def test_unbounded_policy_keeps_going_until_success() -> None:
    calls = 0

    async def operation() -> int:
        nonlocal calls
        calls += 1
        if calls < 12:
            raise CoordinatorUnavailable("down")
        return calls

    policy = RetryPolicy(None, base_delay=0.1, max_delay=0.4, jitter=0.0)
    sleeper = Sleeper()
    assert await retry_async(operation, policy, name="op", sleep=sleeper) == 12
    assert max(sleeper.delays) == 0.4


def test_with_attempts_changes_only_the_limit() -> None:
    policy = RetryPolicy(5, 0.5, 4.0, multiplier=3.0, jitter=0.1)
    other = policy.with_attempts(None)
    assert other.max_attempts is None
    assert (other.base_delay, other.max_delay, other.multiplier, other.jitter) == (
        0.5,
        4.0,
        3.0,
        0.1,
    )


def test_metrics_count_and_reject_unknown_names() -> None:
    metrics = RuntimeMetrics()
    metrics.increment("retry_count")
    metrics.increment("heartbeat_success_count", 3)
    snapshot = metrics.snapshot()
    assert snapshot["retry_count"] == 1
    assert snapshot["heartbeat_success_count"] == 3
    assert {
        "heartbeat_failure_count",
        "task_execution_count",
        "task_failure_count",
        "registration_count",
    } <= set(snapshot)
    with pytest.raises(AttributeError, match="unknown metric"):
        metrics.increment("nope")
