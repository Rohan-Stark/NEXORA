from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID


@dataclass(frozen=True, slots=True)
class PlacementCandidate:
    node_id: UUID
    hostname: str
    accepted: bool
    score: float | None
    rejections: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlacementDecision:
    """Outcome of one scheduling decision, stored on the task for explainability."""

    outcome: Literal["placed", "unschedulable"]
    strategy: str
    summary: str
    node_id: UUID | None = None
    score: float | None = None
    candidates: tuple[PlacementCandidate, ...] = field(default=())

    def as_json(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "node_id": str(self.node_id) if self.node_id else None,
            "score": self.score,
            "strategy": self.strategy,
            "candidates": [
                {
                    "node_id": str(c.node_id),
                    "hostname": c.hostname,
                    "accepted": c.accepted,
                    "score": c.score,
                    "rejections": list(c.rejections),
                }
                for c in self.candidates[:50]
            ],
            "summary": self.summary,
        }


@dataclass(frozen=True, slots=True)
class PlacementRecord:
    """What the scheduler stores next to a placement, in the same transaction (placement_history)."""

    decision_id: UUID
    trigger: str
    scheduler_version: str
    explanation: dict[str, Any]
    reason: str
    candidate_count: int
    node_hostname: str | None = None
