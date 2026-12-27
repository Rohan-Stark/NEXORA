from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from nexora_coordinator.core.exceptions import AuthenticationRequired, InvalidToken
from nexora_coordinator.core.logger import bind_log_context
from nexora_coordinator.core.security import (
    INVITE_TOKEN_PREFIX,
    NODE_TOKEN_PREFIX,
    tokens_equal,
)
from nexora_coordinator.dependencies.container import Container
from nexora_coordinator.domain.models import Node

DEFAULT_SCOPE = "default"

_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="bearerAuth",
    description="Join token for registration, node token for agents, operator token for operators.",
)


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


ContainerDep = Annotated[Container, Depends(get_container)]
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


@dataclass(frozen=True, slots=True)
class Principal:
    scope: str
    invite_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class NodePrincipal:
    node: Node
    scope: str


def _bearer_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    if credentials is None or not credentials.credentials:
        raise AuthenticationRequired()
    return credentials.credentials


async def require_join_token(credentials: Credentials, container: ContainerDep) -> Principal:
    token = _bearer_token(credentials)
    if tokens_equal(token, container.settings.auth_join_token.get_secret_value()):
        return Principal(DEFAULT_SCOPE)
    if token.startswith(INVITE_TOKEN_PREFIX):
        invite = await container.invites.verify_claim_token(token)
        if invite is not None:
            return Principal(invite.owner_scope, invite_id=invite.id)
    raise InvalidToken()


async def require_operator(credentials: Credentials, container: ContainerDep) -> Principal:
    token = _bearer_token(credentials)
    if not tokens_equal(token, container.settings.auth_operator_token.get_secret_value()):
        raise InvalidToken()
    return Principal(DEFAULT_SCOPE)


async def require_node(credentials: Credentials, container: ContainerDep) -> NodePrincipal:
    token = _bearer_token(credentials)
    if not token.startswith(NODE_TOKEN_PREFIX):
        raise InvalidToken()
    node = await container.nodes.authenticate(token)
    bind_log_context(node_id=str(node.id))
    return NodePrincipal(node, node.owner_scope)


JoinPrincipal = Annotated[Principal, Depends(require_join_token)]
OperatorPrincipal = Annotated[Principal, Depends(require_operator)]
NodeAuth = Annotated[NodePrincipal, Depends(require_node)]
