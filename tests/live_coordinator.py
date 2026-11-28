"""A real coordinator on a real TCP port for agent integration and e2e tests."""

import asyncio
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest_asyncio
import uvicorn
from support import Stack


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class LiveCoordinator:
    """The coordinator app of a `Stack`, served over loopback HTTP; can be stopped and restarted."""

    def __init__(self, stack: Stack) -> None:
        self.stack = stack
        self.port = free_port()
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def running(self) -> bool:
        return self._server is not None

    async def start(self) -> None:
        # lifespan is off: the stack wires the container itself (see tests/integration/conftest.py)
        config = uvicorn.Config(
            self.stack.app,
            host="127.0.0.1",
            port=self.port,
            lifespan="off",
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._task = asyncio.create_task(self._server.serve())
        for _ in range(250):
            if self._server.started:
                return
            if self._task.done():
                self._task.result()
            await asyncio.sleep(0.02)
        raise RuntimeError("the live coordinator did not start")

    async def stop(self) -> None:
        if self._server is None or self._task is None:
            return
        self._server.should_exit = True
        await asyncio.wait_for(self._task, 15)
        self._server = None
        self._task = None


@pytest_asyncio.fixture
async def live_coordinator(
    stack_factory: Callable[..., Awaitable[Stack]],
) -> AsyncIterator[LiveCoordinator]:
    live = LiveCoordinator(await stack_factory())
    await live.start()
    yield live
    await live.stop()


def node_ref(node_id: Any) -> Any:
    """What `Stack.assign` needs from a node: its id."""

    class _Node:
        id = node_id

    return _Node()
