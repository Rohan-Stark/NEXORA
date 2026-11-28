"""Errors of the container runtime abstraction; each carries a stable code and a retry hint."""

from typing import Any

from nexora_agent.exceptions import AgentError


class DockerError(AgentError):
    code = "docker_error"


class DockerUnavailable(DockerError):
    """The Docker daemon cannot be reached (not running, no permission, connection lost)."""

    code = "docker_unavailable"
    retryable = True


class DockerTimeout(DockerError):
    code = "docker_timeout"
    retryable = True


class ImageNotFound(DockerError):
    code = "image_not_found"


class ImagePullError(DockerError):
    """A pull failed; `permanent` is true for a missing image or denied access (retrying is pointless)."""

    code = "image_pull_failed"

    def __init__(self, message: str, *, permanent: bool = False, **context: Any) -> None:
        super().__init__(message, retryable=not permanent, permanent=permanent, **context)
        self.permanent = permanent


class ImageRejected(DockerError):
    """The agent's image policy does not allow this image."""

    code = "image_not_allowed"


class ContainerNotFound(DockerError):
    code = "container_not_found"


class ContainerCreateError(DockerError):
    code = "container_create_failed"


class ContainerStartError(DockerError):
    code = "container_start_failed"
