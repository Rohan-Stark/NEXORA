import contextlib
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from nexora_agent.execution.docker.docker_client import default_sdk_client

CLIENT_TIMEOUT_SECONDS = 3


class DockerInfo(BaseModel):
    """Docker reachability is a reported node condition, never a startup failure (agent skill, rule 7)."""

    model_config = ConfigDict(frozen=True)

    available: bool
    version: str | None = None
    detail: str | None = None


def _default_client() -> Any:
    return default_sdk_client(CLIENT_TIMEOUT_SECONDS)


def collect_docker(client_factory: Callable[[], Any] = _default_client) -> DockerInfo:
    client: Any = None
    try:
        client = client_factory()
        client.ping()
        version = str(client.version().get("Version", "")) or None
        return DockerInfo(available=True, version=version)
    except PermissionError:
        return DockerInfo(available=False, detail="permission denied on the Docker endpoint")
    except Exception as error:  # the Docker SDK raises many unrelated types
        return DockerInfo(available=False, detail=f"docker unreachable: {type(error).__name__}")
    finally:
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()
