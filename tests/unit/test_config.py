from pathlib import Path

import pytest
from pydantic import ValidationError
from support import JOIN_TOKEN, OPERATOR_TOKEN, SECRET_KEY, make_settings

from nexora_coordinator.core.config import Settings, load_settings

pytestmark = pytest.mark.unit

DB = "postgresql+asyncpg://user:pw@localhost:5432/nexora"
REDIS = "redis://localhost:6379/0"


def build(**overrides: object) -> Settings:
    values: dict[str, object] = {"database_url": DB, "redis_url": REDIS, **overrides}
    return make_settings(
        str(values.pop("database_url")), str(values.pop("redis_url")), "t:", **values
    )


def test_valid_settings_apply_documented_defaults() -> None:
    settings = build()
    assert settings.agent_heartbeat_interval_seconds == 5
    assert settings.liveness_persist_interval_seconds == 30
    assert settings.liveness_offline_after_seconds == 45
    assert settings.scheduler_allocatable_fraction == 0.9
    assert settings.logs_entries_per_task_max == 20_000
    assert settings.api_version == "0.1.0"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_url", "postgresql://u:p@h/db"),
        ("database_url", "sqlite+aiosqlite:///x.db"),
        ("redis_url", "http://localhost"),
        ("secret_key", "too-short"),
        ("auth_join_token", "dmo_" + "x" * 40),
        ("auth_join_token", "dmj_short"),
        ("auth_operator_token", "dmj_" + "x" * 40),
        ("api_version", "v1"),
        ("log_level", "LOUD"),
        ("http_port", 0),
        ("scheduler_allocatable_fraction", 1.5),
    ],
)
def test_invalid_values_are_rejected_at_startup(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        build(**{field: value})


def test_offline_window_must_exceed_persist_plus_heartbeat_interval() -> None:
    with pytest.raises(ValidationError, match="liveness_offline_after_seconds"):
        build(liveness_offline_after_seconds=35)
    assert build(liveness_offline_after_seconds=36).liveness_offline_after_seconds == 36


def test_log_level_is_case_insensitive() -> None:
    assert build(log_level="debug").log_level == "DEBUG"


def test_docs_are_disabled_in_production() -> None:
    assert build(app_env="development").docs_enabled is True
    assert build(app_env="production").docs_enabled is False


def test_secrets_are_not_shown_in_repr() -> None:
    text = repr(build())
    assert SECRET_KEY not in text
    assert JOIN_TOKEN not in text
    assert OPERATOR_TOKEN not in text


def test_load_settings_reads_prefixed_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)  # no .env file here
    monkeypatch.setenv("NEXORA_DATABASE_URL", DB)
    monkeypatch.setenv("NEXORA_REDIS_URL", REDIS)
    monkeypatch.setenv("NEXORA_SECRET_KEY", SECRET_KEY)
    monkeypatch.setenv("NEXORA_AUTH_JOIN_TOKEN", JOIN_TOKEN)
    monkeypatch.setenv("NEXORA_AUTH_OPERATOR_TOKEN", OPERATOR_TOKEN)
    monkeypatch.setenv("NEXORA_APP_ENV", "production")
    settings = load_settings()
    assert settings.app_env == "production"
    assert settings.database_url == DB


def test_missing_required_environment_fails_loudly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    for name in (
        "NEXORA_DATABASE_URL",
        "NEXORA_REDIS_URL",
        "NEXORA_SECRET_KEY",
        "NEXORA_AUTH_JOIN_TOKEN",
        "NEXORA_AUTH_OPERATOR_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError):
        load_settings()


def test_deployment_names_and_nexora_precedence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    values = {
        "DATABASE_URL": DB,
        "REDIS_URL": REDIS,
        "APP_ENV": "production",
        "LOG_LEVEL": "error",
        "SECRET_KEY": SECRET_KEY,
        "API_VERSION": "0.2.1",
    }
    for name, value in values.items():
        monkeypatch.delenv(f"NEXORA_{name}", raising=False)
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("NEXORA_AUTH_JOIN_TOKEN", JOIN_TOKEN)
    monkeypatch.setenv("NEXORA_AUTH_OPERATOR_TOKEN", OPERATOR_TOKEN)
    config = load_settings()
    assert (config.database_url, config.redis_url) == (DB, REDIS)
    assert (config.app_env, config.log_level, config.api_version) == (
        "production",
        "ERROR",
        "0.2.1",
    )
    assert config.secret_key.get_secret_value() == SECRET_KEY
    monkeypatch.setenv("NEXORA_LOG_LEVEL", "warning")
    assert load_settings().log_level == "WARNING"
