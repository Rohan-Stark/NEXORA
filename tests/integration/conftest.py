import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from live_coordinator import live_coordinator  # noqa: F401 - fixture for the agent tests
from redis.asyncio import Redis
from sqlalchemy.engine import make_url
from support import ManualClock, Stack, admin_sql, make_settings, run_alembic

from nexora_coordinator.core.config import Settings
from nexora_coordinator.main import build_container, create_app

TABLES = (
    "connect_invites, scheduler_events, placement_history, task_events, execution_results, "
    "task_logs, tasks, heartbeats, nodes"
)


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.fail(
            f"{name} is not set. Integration tests need real PostgreSQL and Redis "
            "(docker compose up -d); see docs/testing/strategy.md.",
            pytrace=False,
        )
    return value


@pytest.fixture(scope="session")
def admin_database_url() -> str:
    return _require_env("NEXORA_TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def redis_url() -> str:
    return _require_env("NEXORA_TEST_REDIS_URL")


@pytest.fixture(scope="session")
def database_url(admin_database_url: str) -> Iterator[str]:
    """A throwaway database created from the real Alembic migrations."""
    name = f"nexora_test_{uuid4().hex[:10]}"
    asyncio.run(admin_sql(admin_database_url, f'CREATE DATABASE "{name}"'))
    url = make_url(admin_database_url).set(database=name).render_as_string(hide_password=False)
    run_alembic(url, "upgrade", "head")
    yield url
    asyncio.run(admin_sql(admin_database_url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session")
def key_prefix() -> str:
    return f"nexora-test-{uuid4().hex[:8]}:"


@pytest.fixture
def settings(database_url: str, redis_url: str, key_prefix: str) -> Settings:
    return make_settings(database_url, redis_url, key_prefix)


async def _reset(stack: Stack) -> None:
    async with stack.container.engine.begin() as connection:
        await connection.execute(sa.text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    redis: Redis = stack.container.redis
    async for key in redis.scan_iter(match=f"{stack.settings.redis_key_prefix}*"):
        await redis.delete(key)


StackFactory = Callable[..., Awaitable[Stack]]


@pytest_asyncio.fixture
async def stack_factory(
    database_url: str, redis_url: str, key_prefix: str
) -> AsyncIterator[StackFactory]:
    """Builds coordinator apps on the real services.

    The container is wired directly (ASGI transport does not run the lifespan), so a test can
    point an app at an unreachable dependency without tripping the startup check.
    """
    created: list[Stack] = []

    async def make(*, reset: bool = True, **overrides: Any) -> Stack:
        settings = make_settings(
            overrides.pop("database_url", database_url),
            overrides.pop("redis_url", redis_url),
            key_prefix,
            **overrides,
        )
        clock = ManualClock()
        app = create_app(settings, clock)
        app.state.container = build_container(settings, clock)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        stack = Stack(app, client, app.state.container, clock, settings)
        created.append(stack)
        if reset:
            await _reset(stack)
        return stack

    yield make
    for stack in created:
        await stack.client.aclose()
        await stack.container.redis.aclose()
        await stack.container.engine.dispose()


@pytest_asyncio.fixture
async def stack(stack_factory: StackFactory) -> Stack:
    return await stack_factory()
