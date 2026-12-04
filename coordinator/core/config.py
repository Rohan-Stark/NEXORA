from typing import Literal, Self

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NEXORA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        hide_input_in_errors=True,
    )

    database_url: str = Field(
        repr=False, validation_alias=AliasChoices("NEXORA_DATABASE_URL", "DATABASE_URL")
    )

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg://")
        return value


class Settings(DatabaseSettings):
    """Validated coordinator startup configuration."""

    app_env: Literal["development", "test", "production"] = Field(
        default="development", validation_alias=AliasChoices("NEXORA_APP_ENV", "APP_ENV")
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="INFO", validation_alias=AliasChoices("NEXORA_LOG_LEVEL", "LOG_LEVEL")
    )
    api_version: str = Field(
        default="0.1.0",
        pattern=r"^\d+\.\d+(\.\d+)?$",
        validation_alias=AliasChoices("NEXORA_API_VERSION", "API_VERSION"),
    )
    http_host: str = "127.0.0.1"
    http_port: int = Field(default=8000, ge=1, le=65535)
    discovery_enabled: bool = True
    discovery_port: int = Field(default=8478, ge=1, le=65535)

    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout_seconds: float = Field(default=10.0, gt=0)
    redis_url: str = Field(
        repr=False, validation_alias=AliasChoices("NEXORA_REDIS_URL", "REDIS_URL")
    )
    redis_key_prefix: str = Field(default="nexora:", min_length=1, max_length=64)
    dependency_check_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    secret_key: SecretStr = Field(
        min_length=32, validation_alias=AliasChoices("NEXORA_SECRET_KEY", "SECRET_KEY")
    )
    auth_join_token: SecretStr = Field(min_length=32)
    auth_operator_token: SecretStr = Field(min_length=32)

    agent_heartbeat_interval_seconds: int = Field(default=5, ge=1, le=300)
    liveness_persist_interval_seconds: int = Field(default=30, ge=1)
    liveness_offline_after_seconds: int = Field(default=45, ge=2)
    liveness_sweep_interval_seconds: float = Field(default=5.0, gt=0)
    liveness_sweeper_enabled: bool = True

    tasks_assignment_timeout_seconds: int = Field(default=600, ge=1)
    tasks_node_lost_grace_seconds: int = Field(default=120, ge=1)
    tasks_run_timeout_grace_seconds: int = Field(default=120, ge=0)
    tasks_agent_lost_missed_heartbeats: int = Field(default=2, ge=1)
    retention_heartbeats_days: int = Field(default=7, ge=1)
    retention_logs_days: int = Field(default=14, ge=1)
    retention_tasks_days: int = Field(default=90, ge=1)

    scheduler_enabled: bool = True
    scheduler_interval_seconds: float = Field(default=2.0, gt=0)
    scheduler_batch_size: int = Field(default=50, ge=1, le=1000)
    scheduler_strategy: Literal["spread", "pack"] = "spread"
    scheduler_allocatable_fraction: float = Field(default=0.9, gt=0, le=1)
    scheduler_overload_threshold_percent: float = Field(default=95.0, gt=0, le=100)
    scheduler_weight_cpu: float = Field(default=0.30, ge=0)
    scheduler_weight_ram: float = Field(default=0.30, ge=0)
    scheduler_weight_gpu: float = Field(default=0.25, ge=0)
    scheduler_weight_health: float = Field(default=0.10, ge=0)
    scheduler_weight_failures: float = Field(default=0.05, ge=0)
    scheduler_gpu_idle_penalty: float = Field(default=60.0, ge=0, le=100)
    scheduler_require_container_runtime: bool = True

    failover_enabled: bool = True
    failover_interval_seconds: float = Field(default=5.0, gt=0)
    failover_heartbeat_timeout_seconds: int = Field(default=40, ge=2)
    failover_running_grace_seconds: int = Field(default=120, ge=0)
    failover_exclusion_seconds: int = Field(default=300, ge=0)
    failover_failure_window_seconds: int = Field(default=3600, ge=1)
    failover_max_assignments: int = Field(default=3, ge=1, le=10)
    failover_reschedule_start_failures: bool = False

    logs_entries_per_task_max: int = Field(default=20_000, ge=1)
    logs_bytes_per_task_max: int = Field(default=10 * 1024 * 1024, ge=1024)
    logs_message_max_bytes: int = Field(default=8192, ge=64, le=8192)
    logs_batch_max_entries: int = Field(default=500, ge=1, le=500)
    logs_batch_max_bytes: int = Field(default=256 * 1024, ge=1024, le=256 * 1024)
    logs_late_grace_seconds: int = Field(default=600, ge=0)

    http_max_body_bytes: int = Field(default=1024 * 1024, ge=1024)
    slow_request_threshold_ms: int = Field(default=1000, ge=1)

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("redis_url")
    @classmethod
    def _check_redis_url(cls, value: str) -> str:
        if not value.startswith(("redis://", "rediss://")):
            raise ValueError("must start with redis:// or rediss://")
        return value

    @field_validator("auth_join_token")
    @classmethod
    def _check_join_token(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("dmj_"):
            raise ValueError("must start with dmj_")
        return value

    @field_validator("auth_operator_token")
    @classmethod
    def _check_operator_token(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("dmo_"):
            raise ValueError("must start with dmo_")
        return value

    @model_validator(mode="after")
    def _check_liveness_invariant(self) -> Self:
        minimum = self.liveness_persist_interval_seconds + self.agent_heartbeat_interval_seconds
        if self.liveness_offline_after_seconds <= minimum:
            raise ValueError(
                "liveness_offline_after_seconds must exceed "
                "liveness_persist_interval_seconds + agent_heartbeat_interval_seconds"
            )
        return self

    @model_validator(mode="after")
    def _check_scheduler_invariants(self) -> Self:
        weights = (
            self.scheduler_weight_cpu,
            self.scheduler_weight_ram,
            self.scheduler_weight_gpu,
            self.scheduler_weight_health,
            self.scheduler_weight_failures,
        )
        if sum(weights) <= 0:
            raise ValueError("at least one scheduler_weight_* must be greater than zero")
        floor = self.liveness_persist_interval_seconds + self.agent_heartbeat_interval_seconds
        if self.failover_heartbeat_timeout_seconds <= floor:
            raise ValueError(
                "failover_heartbeat_timeout_seconds must exceed "
                "liveness_persist_interval_seconds + agent_heartbeat_interval_seconds"
            )
        return self

    @property
    def docs_enabled(self) -> bool:
        return self.app_env != "production"


def load_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
