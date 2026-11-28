from abc import ABC, abstractmethod

from nexora_agent.exceptions import ExecutionFailure
from nexora_agent.execution.context import ExecutionContext
from nexora_agent.execution.result import ExecutionResult


class RunningExecution(ABC):
    """A started execution: wait for its result or stop it."""

    @property
    @abstractmethod
    def handle(self) -> str:
        """Identifier reported to the coordinator as the execution's `container_id`."""

    @property
    @abstractmethod
    def pid(self) -> int | None: ...

    @property
    @abstractmethod
    def create_time(self) -> float | None: ...

    @abstractmethod
    async def wait(self) -> ExecutionResult: ...

    @abstractmethod
    async def stop(self, reason: str) -> None: ...


class ExecutionEngine(ABC):
    """Runs task commands. Implementations: local processes now, Docker containers later."""

    @abstractmethod
    async def start(self, context: ExecutionContext) -> RunningExecution:
        """Start the command; raises ExecutionFailure when it cannot be started."""

    async def execute(self, context: ExecutionContext) -> ExecutionResult:
        try:
            running = await self.start(context)
        except ExecutionFailure as failure:
            return ExecutionResult.start_failure(failure.message)
        return await running.wait()
