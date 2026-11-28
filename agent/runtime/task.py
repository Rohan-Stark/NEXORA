from dataclasses import dataclass, field
from uuid import UUID


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """A validated task assignment as the runtime executes it."""

    task_id: UUID
    attempt: int
    name: str
    image: str
    command: tuple[str, ...]
    timeout_seconds: int
    environment: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> tuple[UUID, int]:
        return (self.task_id, self.attempt)
