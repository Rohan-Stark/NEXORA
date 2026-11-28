from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import ClassVar
from uuid import UUID

from nexora_coordinator.domain.readmodels import Page
from nexora_coordinator.services.scheduler.enums import PlacementOutcome
from nexora_coordinator.services.scheduler.models import (
    CycleReport,
    FilterResult,
    NodeEvaluation,
    NodeSnapshot,
    PlacementRequest,
    PlacementResult,
    SchedulingPolicy,
    StoredPlacement,
    TaskRequirement,
)


class NodeFilter(ABC):
    """One hard constraint. Filters never short-circuit each other, so rejection reasons are complete."""

    name: ClassVar[str]

    @abstractmethod
    def evaluate(
        self, node: NodeSnapshot, request: PlacementRequest, policy: SchedulingPolicy
    ) -> FilterResult: ...


class NodeSelector(ABC):
    """Chooses one node among the feasible, scored candidates; must be deterministic."""

    @abstractmethod
    def select(self, candidates: Sequence[NodeEvaluation]) -> NodeEvaluation | None: ...


class PlacementEngine(ABC):
    """Pure decision function: no I/O, identical inputs give identical decisions."""

    @abstractmethod
    def decide(
        self,
        request: PlacementRequest,
        nodes: Sequence[NodeSnapshot],
        policy: SchedulingPolicy,
    ) -> PlacementResult: ...


class SchedulerService(ABC):
    """Public contract of the scheduler. SQLAlchemy objects never cross this boundary."""

    @abstractmethod
    async def schedule_task(self, task_id: UUID) -> PlacementResult:
        """Place one queued task now."""

    @abstractmethod
    async def reschedule_task(self, task_id: UUID, reason: str = "manual") -> PlacementResult:
        """Move an assigned (not yet started) or queued task to the best other node."""

    @abstractmethod
    async def evaluate_candidates(
        self, requirement: TaskRequirement, scope: str, *, strategy: str | None = None
    ) -> PlacementResult:
        """Dry run: decide for a hypothetical task without storing anything."""

    @abstractmethod
    async def explain_placement(self, task_id: UUID, scope: str) -> StoredPlacement:
        """The latest recorded decision of a task, with its explanation."""

    @abstractmethod
    async def list_history(
        self,
        *,
        scope: str,
        task_id: UUID | None,
        node_id: UUID | None,
        outcome: PlacementOutcome | None,
        cursor: str | None,
        limit: int,
    ) -> Page[StoredPlacement]: ...

    @abstractmethod
    def validate_requirements(self, requirement: TaskRequirement) -> list[str]:
        """Semantic problems with a requirement (empty when valid)."""

    @abstractmethod
    async def run_once(self) -> CycleReport:
        """One scheduler cycle: failover detection, then place queued tasks oldest first."""
