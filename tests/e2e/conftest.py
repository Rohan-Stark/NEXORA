"""End-to-end fixtures: the live coordinator fixtures of the integration suite are reused unchanged."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from cluster_support import FAST_SETTINGS, Cluster, ClusterFactory
from integration.conftest import (  # noqa: F401 - re-exported fixtures
    TABLES,
    admin_database_url,
    database_url,
    key_prefix,
    live_coordinator,
    redis_url,
    settings,
    stack,
    stack_factory,
)
from live_coordinator import LiveCoordinator
from redis.asyncio import Redis
from structlog.testing import capture_logs
from support import Stack, make_settings

from nexora_coordinator.core.clock import SystemClock
from nexora_coordinator.main import build_container, create_app


@pytest_asyncio.fixture
async def cluster_factory(
    database_url: str,  # noqa: F811
    redis_url: str,  # noqa: F811
    key_prefix: str,  # noqa: F811
    tmp_path: Path,
) -> AsyncIterator[ClusterFactory]:
    """Builds whole clusters on the system clock: real coordinator loops, real agent processes, short timeouts.

    `redis_url` may be overridden with an unreachable address to run the coordinator without Redis.
    """
    built: list[tuple[Cluster, httpx.AsyncClient]] = []

    async def build(**overrides: Any) -> Cluster:
        coordinator_redis = overrides.pop("redis_url", redis_url)
        config = make_settings(
            database_url, coordinator_redis, key_prefix, **{**FAST_SETTINGS, **overrides}
        )
        clock = SystemClock()
        app = create_app(config, clock)
        app.state.container = build_container(config, clock)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        stack = Stack(app, client, app.state.container, clock, config)  # type: ignore[arg-type]  # noqa: F811
        async with stack.container.engine.begin() as connection:
            await connection.execute(sa.text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        reset = Redis.from_url(
            redis_url
        )  # always the real Redis, even when the coordinator is cut off from it
        async for key in reset.scan_iter(match=f"{key_prefix}*"):
            await reset.delete(key)
        await reset.aclose()
        running = Cluster(stack, LiveCoordinator(stack), tmp_path)
        await running.start()
        built.append((running, client))
        return running

    yield build
    for running, client in built:
        await running.stop()
        await client.aclose()
        await running.stack.container.redis.aclose()
        await running.stack.container.engine.dispose()
    await asyncio.sleep(0)


@pytest_asyncio.fixture
async def cluster(cluster_factory: ClusterFactory) -> Cluster:
    return await cluster_factory()


@pytest.fixture
def coordinator_events() -> Iterator[list[dict[str, Any]]]:
    """Every structured log event the in-process coordinator emits while the test runs."""
    with capture_logs() as events:
        yield events
