from dataclasses import dataclass, field
from uuid import UUID, uuid4

from nexora_agent.exceptions import RegistrationFailure


@dataclass
class NodeIdentity:
    """Who this agent is, as known so far. The session id is new on every process start."""

    node_name: str
    tags: list[str] = field(default_factory=list)
    node_id: UUID | None = None
    machine_id: str | None = None
    session_id: UUID = field(default_factory=uuid4)

    def require_node_id(self) -> UUID:
        if self.node_id is None:
            raise RegistrationFailure("the node is not registered yet", retryable=True)
        return self.node_id
