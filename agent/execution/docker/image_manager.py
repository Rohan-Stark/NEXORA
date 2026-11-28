"""Image resolution: allow-list, pull policy, retry, usage tracking."""

import asyncio
import fnmatch
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryEvent, RetryPolicy, Sleep, retry_async
from nexora_agent.execution.docker.docker_client import DockerClient
from nexora_agent.execution.docker.errors import ImageNotFound, ImagePullError, ImageRejected
from nexora_agent.execution.docker.models import ImageInfo
from nexora_agent.logging.logger import get_logger

_log = get_logger(__name__)
_REFERENCE = re.compile(
    r"^(?:[a-z0-9]+(?:[._-][a-z0-9]+)*(?::[0-9]+)?/)?"  # registry host with optional port
    r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*"  # path components
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?"  # tag
    r"(?:@sha256:[a-f0-9]{64})?$"  # digest
)
DEFAULT_ALLOWED_IMAGES = ("python", "node", "ubuntu")
_LIBRARY_PREFIXES = ("docker.io/library/", "index.docker.io/library/", "library/")


class PullPolicy(StrEnum):
    IF_NOT_PRESENT = "if_not_present"
    ALWAYS = "always"
    NEVER = "never"


@dataclass(slots=True)
class ImageUsage:
    reference: str
    image_id: str | None = None
    pulls: int = 0
    uses: int = 0
    last_used_at: datetime | None = None
    last_pull_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class ResolvedImage:
    info: ImageInfo
    pulled: bool
    pull_seconds: float | None


def repository_of(reference: str) -> str:
    """The repository name without registry-library prefix, tag or digest (`python:3.12` -> `python`)."""
    name = reference.split("@", 1)[0]
    head, _, tail = name.rpartition(":")
    if head and "/" not in tail:
        name = head
    for prefix in _LIBRARY_PREFIXES:
        if name.startswith(prefix):
            return name[len(prefix) :]
    return name


class ImageManager:
    """Resolves a task's image to something the runtime has locally.

    Supported images are an allow-list of repository patterns (default: python, node, ubuntu), so
    adding an image family is a configuration change, not a code change.
    """

    def __init__(
        self,
        client: DockerClient,
        *,
        policy: PullPolicy = PullPolicy.IF_NOT_PRESENT,
        pull_timeout_seconds: float = 300.0,
        allowed: tuple[str, ...] = DEFAULT_ALLOWED_IMAGES,
        retry: RetryPolicy | None = None,
        metrics: RuntimeMetrics | None = None,
        sleep: Sleep = asyncio.sleep,
        on_retry: Callable[[RetryEvent], None] | None = None,
    ) -> None:
        self._client = client
        self._policy = policy
        self._pull_timeout = pull_timeout_seconds
        self._allowed = allowed
        self._retry = retry or RetryPolicy(3, 1.0, 10.0)
        self._metrics = metrics
        self._sleep = sleep
        self._on_retry = on_retry
        self._usage: dict[str, ImageUsage] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def policy(self) -> PullPolicy:
        return self._policy

    def validate(self, reference: str) -> str:
        """The normalised reference, or ImageRejected."""
        image = reference.strip()
        if not image or len(image) > 255 or not _REFERENCE.fullmatch(image):
            raise ImageRejected(f"'{image[:64]}' is not a valid image reference")
        repository = repository_of(image)
        if not any(fnmatch.fnmatchcase(repository, pattern) for pattern in self._allowed):
            raise ImageRejected(
                f"image '{repository}' is not on this node's allow-list ({', '.join(self._allowed)})",
                allowed=list(self._allowed),
            )
        return image

    async def exists(self, reference: str) -> bool:
        return await self._client.inspect_image(reference) is not None

    async def ensure(
        self, reference: str, *, on_pull: Callable[[], None] | None = None
    ) -> ResolvedImage:
        """Make the image available locally according to the pull policy.

        `on_pull` runs right before a pull starts (the caller marks the PULLING_IMAGE state).
        """
        image = self.validate(reference)
        async with self._locks.setdefault(image, asyncio.Lock()):
            local = await self._client.inspect_image(image)
            if local is not None and self._policy is not PullPolicy.ALWAYS:
                self._touch(image, local, pulled_seconds=None)
                return ResolvedImage(local, pulled=False, pull_seconds=None)
            if self._policy is PullPolicy.NEVER:
                raise ImageNotFound(
                    f"image '{image}' is not present and the pull policy is 'never'"
                )
            if on_pull is not None:
                on_pull()
            return await self._pull(image)

    async def update(self, reference: str) -> ResolvedImage:
        """Pull again regardless of what is cached."""
        image = self.validate(reference)
        async with self._locks.setdefault(image, asyncio.Lock()):
            return await self._pull(image)

    async def _pull(self, image: str) -> ResolvedImage:
        began = time.monotonic()
        info = await retry_async(
            lambda: self._client.pull_image(image, timeout_seconds=self._pull_timeout),
            self._retry,
            name="image_pull",
            on_retry=self._note_retry,
            sleep=self._sleep,
        )
        seconds = round(time.monotonic() - began, 3)
        if self._metrics is not None:
            self._metrics.increment("image_pull_count")
            self._metrics.observe("container_pull_time", seconds)
        self._touch(image, info, pulled_seconds=seconds)
        _log.info("image.pulled", image=image, seconds=seconds, image_id=info.image_id[:19])
        return ResolvedImage(info, pulled=True, pull_seconds=seconds)

    def _note_retry(self, event: RetryEvent) -> None:
        _log.warning("image.pull_retry", attempt=event.attempt, delay=round(event.delay, 2))
        if self._on_retry is not None:
            self._on_retry(event)

    def _touch(self, image: str, info: ImageInfo, *, pulled_seconds: float | None) -> None:
        usage = self._usage.setdefault(image, ImageUsage(image))
        usage.image_id = info.image_id
        usage.uses += 1
        usage.last_used_at = datetime.now(UTC)
        if pulled_seconds is not None:
            usage.pulls += 1
            usage.last_pull_seconds = pulled_seconds

    def usage(self) -> list[ImageUsage]:
        return sorted(self._usage.values(), key=lambda item: item.reference)


__all__ = [
    "DEFAULT_ALLOWED_IMAGES",
    "ImageManager",
    "ImagePullError",
    "ImageUsage",
    "PullPolicy",
    "ResolvedImage",
    "repository_of",
]
