import ipaddress
import json
import re
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    AliasChoices,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from nexora_agent.app.osdep import default_state_dir
from nexora_agent.exceptions import ConfigurationError

_NODE_NAME = re.compile(r"^[A-Za-z0-9._-]{1,253}$")
_TAG = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,62}$")
MAX_TAGS = 32
LogLevelName = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
Environment = Literal["development", "staging", "production", "test"]


def _alias(name: str) -> AliasChoices:
    """Both `NEXORA_AGENT_<NAME>` and the plain `<NAME>` environment variable are accepted."""
    return AliasChoices(f"NEXORA_AGENT_{name.upper()}", name.upper())


class AgentSettings(BaseSettings):
    """All agent configuration, loaded from the environment and validated at startup."""

    model_config = SettingsConfigDict(
        env_prefix="NEXORA_AGENT_", extra="ignore", populate_by_name=True
    )

    node_name: str | None = Field(default=None, validation_alias=_alias("node_name"))
    coordinator_url: str = Field(validation_alias=_alias("coordinator_url"))
    join_token: SecretStr = Field(min_length=8, validation_alias=_alias("join_token"))
    heartbeat_interval: float = Field(
        default=5.0, ge=0.1, le=30.0, validation_alias=_alias("heartbeat_interval")
    )
    log_level: LogLevelName = Field(default="INFO", validation_alias=_alias("log_level"))
    node_tags: Annotated[list[str], NoDecode] = Field(
        default_factory=list, validation_alias=_alias("node_tags")
    )
    environment: Environment = Field(default="development", validation_alias=_alias("environment"))

    state_dir: Path = Field(default_factory=default_state_dir, validation_alias=_alias("state_dir"))
    http_connect_timeout: float = Field(default=5.0, gt=0, le=60)
    http_timeout: float = Field(default=15.0, gt=0, le=120)
    offline_after_failed_heartbeats: int = Field(default=3, ge=1, le=100)

    retry_max_attempts: int = Field(default=5, ge=1, le=100)
    retry_base_delay: float = Field(default=0.5, gt=0, le=60)
    retry_max_delay: float = Field(default=30.0, gt=0, le=600)
    retry_jitter: float = Field(default=0.2, ge=0.0, le=1.0)

    log_flush_interval: float = Field(default=1.0, gt=0, le=60)
    log_max_pending_entries: int = Field(default=50_000, ge=100)
    log_final_flush_timeout: float = Field(default=10.0, ge=0, le=300)
    outbox_max_entries: int = Field(default=1_000, ge=1)

    shutdown_grace_seconds: float = Field(default=10.0, ge=0, le=600)
    kill_grace_seconds: float = Field(default=5.0, ge=0, le=60)
    task_output_capture_bytes: int = Field(default=65_536, ge=0, le=16_777_216)

    health_enabled: bool = True
    health_host: str = "127.0.0.1"
    health_port: int = Field(default=8477, ge=0, le=65_535)

    execution_engine: Literal["docker", "local"] = "docker"
    container_network: Literal["none", "bridge"] = "none"
    container_user: str | None = "65534:65534"
    container_read_only: bool = True
    container_pids_limit: int = Field(default=256, ge=16, le=32_768)
    container_disk_limit_mib: int = Field(default=256, ge=16, le=65_536)
    container_max_cpu_cores: float | None = Field(default=None, gt=0)
    container_max_memory_mib: int | None = Field(default=None, ge=16)
    image_pull_policy: Literal["if_not_present", "always", "never"] = "if_not_present"
    image_pull_timeout: float = Field(default=300.0, gt=0, le=3600)
    allowed_images: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["python", "node", "ubuntu"]
    )
    monitor_interval: float = Field(default=5.0, gt=0, le=300)
    watchdog_interval: float = Field(default=5.0, gt=0, le=300)
    watchdog_grace_seconds: float = Field(default=15.0, ge=0, le=600)
    log_drain_timeout: float = Field(default=10.0, ge=0, le=300)
    execution_archive_keep: int = Field(default=50, ge=0, le=10_000)

    @field_validator("node_name")
    @classmethod
    def _node_name(cls, value: str | None) -> str | None:
        if value is not None and not _NODE_NAME.fullmatch(value):
            raise ValueError("may only contain letters, digits, '.', '_' and '-' (1 to 253 chars)")
        return value

    @field_validator("coordinator_url")
    @classmethod
    def _coordinator_url(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be an http:// or https:// URL with a host")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("must not contain credentials, a query string or a fragment")
        return value.strip().rstrip("/")

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, value: Any) -> Any:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("environment", mode="before")
    @classmethod
    def _lower(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("node_tags", mode="before")
    @classmethod
    def _split_tags(cls, value: Any) -> Any:
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    return json.loads(text)
                except json.JSONDecodeError as error:
                    raise ValueError("must be a JSON list or a comma-separated string") from error
            return [item.strip() for item in text.split(",") if item.strip()]
        return value

    @field_validator("node_tags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        tags = list(dict.fromkeys(tag.strip().lower() for tag in value))
        if len(tags) > MAX_TAGS:
            raise ValueError(f"at most {MAX_TAGS} tags are allowed")
        for tag in tags:
            if not _TAG.fullmatch(tag):
                raise ValueError(
                    f"invalid tag '{tag[:32]}': use lowercase letters, digits, '.', '_', ':' and '-'"
                )
        return tags

    @field_validator("allowed_images", mode="before")
    @classmethod
    def _split_images(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("allowed_images")
    @classmethod
    def _images(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError(
                "at least one image pattern is required (use '*' to allow every image)"
            )
        for pattern in value:
            if not re.fullmatch(r"[A-Za-z0-9._/*?-]{1,128}", pattern):
                raise ValueError(f"invalid image pattern '{pattern[:32]}'")
        return value

    @field_validator("container_user", mode="before")
    @classmethod
    def _container_user(cls, value: Any) -> Any:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None  # the image's own user
            if text in ("root", "0") or text.startswith(("root:", "0:")):
                raise ValueError("containers may not run as root")
            if not re.fullmatch(r"[A-Za-z0-9_.-]+(:[A-Za-z0-9_.-]+)?", text):
                raise ValueError("must look like 'name', 'uid' or 'uid:gid'")
            return text
        return value

    @field_validator("health_host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        if value == "localhost":
            return value
        try:
            address = ipaddress.ip_address(value)
        except ValueError as error:
            raise ValueError("must be a loopback IP address or 'localhost'") from error
        if not address.is_loopback:
            raise ValueError("the health endpoint may only listen on a loopback address (DM-0027)")
        return value

    @model_validator(mode="after")
    def _delays_ordered(self) -> Self:
        if self.retry_base_delay > self.retry_max_delay:
            raise ValueError("retry_base_delay must not exceed retry_max_delay")
        return self


def load_settings(**overrides: Any) -> AgentSettings:
    """Load settings, turning validation errors into one readable ConfigurationError."""
    try:
        return AgentSettings(**overrides)
    except ValidationError as error:
        problems = [
            {
                "field": ".".join(str(part) for part in item["loc"]),
                "problem": item["msg"],
            }
            for item in error.errors(include_input=False, include_url=False)
        ]
        summary = "; ".join(f"{item['field']}: {item['problem']}" for item in problems)
        raise ConfigurationError(f"invalid configuration: {summary}", problems=problems) from error
