import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Self

from nexora_agent.exceptions import AgentError

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Exponential backoff with jitter and a hard attempt limit (None means retry until success)."""

    max_attempts: int | None
    base_delay: float
    max_delay: float
    multiplier: float = 2.0
    jitter: float = 0.2

    def __post_init__(self) -> None:
        if self.max_attempts is not None and self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.base_delay <= 0 or self.max_delay < self.base_delay:
            raise ValueError("delays must satisfy 0 < base_delay <= max_delay")
        if self.multiplier < 1.0:
            raise ValueError("multiplier must be at least 1")
        if not 0.0 <= self.jitter <= 1.0:
            raise ValueError("jitter must be between 0 and 1")

    def delay(self, retry_number: int, rng: random.Random | None = None) -> float:
        """Wait before retry number `retry_number` (1 for the first retry); shortened by up to `jitter`."""
        ceiling = min(self.max_delay, self.base_delay * self.multiplier ** max(0, retry_number - 1))
        if self.jitter == 0.0:
            return ceiling
        draw = (rng or _RNG).random()
        return ceiling * (1.0 - self.jitter * draw)

    def with_attempts(self, max_attempts: int | None) -> Self:
        return type(self)(
            max_attempts, self.base_delay, self.max_delay, self.multiplier, self.jitter
        )


@dataclass(frozen=True, slots=True)
class RetryEvent:
    operation: str
    attempt: int
    delay: float
    error: BaseException


_RNG = random.Random()  # noqa: S311 - jitter only, not a security decision


def is_retryable(error: BaseException) -> bool:
    return isinstance(error, AgentError) and error.retryable


async def retry_async[T](
    operation: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    name: str,
    is_retryable_error: Callable[[BaseException], bool] = is_retryable,
    on_retry: Callable[[RetryEvent], None] | None = None,
    sleep: Sleep = asyncio.sleep,
    rng: random.Random | None = None,
) -> T:
    """Run `operation`, retrying retryable failures; the last error is re-raised when attempts run out."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return await operation()
        except Exception as error:
            exhausted = policy.max_attempts is not None and attempt >= policy.max_attempts
            if exhausted or not is_retryable_error(error):
                raise
            delay = policy.delay(attempt, rng)
            if on_retry is not None:
                on_retry(RetryEvent(name, attempt, delay, error))
            await sleep(delay)
