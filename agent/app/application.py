import asyncio
import contextlib
from uuid import UUID

from nexora_agent import __version__
from nexora_agent.app.container import AgentContainer
from nexora_agent.exceptions import AgentAlreadyRunning, AgentError
from nexora_agent.logging.logger import bind_log_context, get_logger
from nexora_agent.state.node_state import NodeRuntimeState

_log = get_logger(__name__)
EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_ALREADY_RUNNING = 3


class AgentApplication:
    """Startup and shutdown sequencing for one agent process."""

    def __init__(self, container: AgentContainer) -> None:
        self._c = container
        self._shut_down = False

    @property
    def container(self) -> AgentContainer:
        return self._c

    async def start(self, stop: asyncio.Event | None = None) -> None:
        """Load state, discover hardware, register, then start heartbeats, polling and the runtime."""
        c = self._c
        bind_log_context(node_name=c.identity.node_name)
        c.store.acquire_lock()
        previous = c.store.load()
        previous_id: UUID | None = previous.node.node_id if previous.node else None
        _log.info(
            "agent.starting",
            version=__version__,
            environment=c.settings.environment,
            coordinator_url=c.settings.coordinator_url,
            tags=c.identity.tags,
            previous_node_id=str(previous_id) if previous_id else None,
            previous_state=previous.runtime_state,
        )
        try:
            await c.registration.discover()
            await c.registration.register(stop, refresh=False)
        except AgentError as error:
            _log.error("agent.start_failed", error_code=error.code, message=error.message)
            raise
        c.heartbeat.start()
        c.polling.start()
        await c.runtime.start()
        if c.health is not None:
            try:
                await c.health.start()
            except OSError as error:
                # The health endpoint is diagnostics only; a busy port must not stop the node.
                _log.warning("health.unavailable", host=c.settings.health_host, error=str(error))
        _log.info("agent.started", node_id=str(c.identity.node_id), state=c.state.state.value)

    async def run(self, stop: asyncio.Event) -> int:
        """Start, wait for a stop request or a fatal runtime error, then shut down."""
        try:
            await self.start(stop)
        except AgentAlreadyRunning as error:
            # Nothing was started and the state directory belongs to the other agent: touch nothing.
            _log.error("agent.already_running", message=error.message)
            self._shut_down = True
            await self._c.api.aclose()
            return EXIT_ALREADY_RUNNING
        except AgentError:
            await self.shutdown()
            # Asked to stop while still registering is a clean exit, not a failure.
            return EXIT_OK if stop.is_set() else EXIT_FAILURE
        except Exception:
            _log.exception("agent.start_crashed")
            await self.shutdown()
            return EXIT_FAILURE
        failed = asyncio.create_task(self._c.runtime.failed.wait())
        requested = asyncio.create_task(stop.wait())
        try:
            await asyncio.wait({failed, requested}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            failed_first = failed.done() and not requested.done()
            for waiter in (failed, requested):
                waiter.cancel()
            await asyncio.gather(failed, requested, return_exceptions=True)
        await self.shutdown()
        return EXIT_FAILURE if failed_first else EXIT_OK

    async def shutdown(self) -> None:
        """Stop polling, drain tasks and flush logs and reports, persist state, release resources."""
        if self._shut_down:
            return
        self._shut_down = True
        c = self._c
        _log.info("agent.stopping")
        c.polling.stop()
        await c.runtime.stop()
        await c.heartbeat.stop()
        if c.health is not None:
            await c.health.stop()
        c.store.state.runtime_state = NodeRuntimeState.OFFLINE.value
        with contextlib.suppress(AgentError):
            c.store.save()
        c.store.release_lock()
        await c.api.aclose()
        _log.info("agent.stopped")
