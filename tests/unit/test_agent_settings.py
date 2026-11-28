import pytest

from nexora_agent.config.settings import AgentSettings, load_settings
from nexora_agent.exceptions import ConfigurationError

pytestmark = pytest.mark.unit

BASE = {"coordinator_url": "http://coordinator.test:8000", "join_token": "dmj_" + "x" * 20}


def settings(**overrides: object) -> AgentSettings:
    return AgentSettings(**{**BASE, **overrides})  # type: ignore[arg-type]


def test_defaults_are_valid_and_secret_is_masked() -> None:
    config = settings()
    assert config.heartbeat_interval == 5.0
    assert config.log_level == "INFO"
    assert config.environment == "development"
    assert config.node_tags == []
    assert config.health_host == "127.0.0.1"
    assert "dmj_" not in repr(config)
    assert config.join_token.get_secret_value().startswith("dmj_")


def test_unprefixed_environment_variables_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COORDINATOR_URL", "https://coordinator.example/api/")
    monkeypatch.setenv("JOIN_TOKEN", "dmj_" + "a" * 20)
    monkeypatch.setenv("NODE_NAME", "gpu-box-1")
    monkeypatch.setenv("HEARTBEAT_INTERVAL", "7.5")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("NODE_TAGS", "gpu, Linux ,gpu,rack:a1")
    monkeypatch.setenv("ENVIRONMENT", "Production")
    config = load_settings()
    assert config.coordinator_url == "https://coordinator.example/api"
    assert config.node_name == "gpu-box-1"
    assert config.heartbeat_interval == 7.5
    assert config.log_level == "DEBUG"
    assert config.node_tags == ["gpu", "linux", "rack:a1"]
    assert config.environment == "production"


def test_prefixed_variable_wins_over_plain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COORDINATOR_URL", "http://plain.test")
    monkeypatch.setenv("NEXORA_AGENT_COORDINATOR_URL", "http://prefixed.test")
    monkeypatch.setenv("JOIN_TOKEN", "dmj_" + "a" * 20)
    assert load_settings().coordinator_url == "http://prefixed.test"


def test_tags_accept_json_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NODE_TAGS", '["a", "b"]')
    assert settings().node_tags == ["a", "b"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("coordinator_url", "ftp://host"),
        ("coordinator_url", "http://"),
        ("coordinator_url", "http://user:pw@host"),
        ("coordinator_url", "http://host?x=1"),
        ("join_token", "short"),
        ("node_name", "bad name!"),
        ("heartbeat_interval", 0.05),
        ("heartbeat_interval", 120),
        ("log_level", "LOUD"),
        ("environment", "moon"),
        ("node_tags", ["UPPER ok but bad chars!"]),
        ("node_tags", [f"t{i}" for i in range(40)]),
        ("health_host", "0.0.0.0"),  # noqa: S104 - asserting that it is rejected
        ("health_host", "example.com"),
        ("health_port", 70000),
        ("retry_jitter", 1.5),
    ],
)
def test_invalid_values_are_rejected(field: str, value: object) -> None:
    with pytest.raises(ConfigurationError) as caught:
        load_settings(**{**BASE, field: value})
    assert caught.value.code == "configuration_invalid"
    assert caught.value.context["problems"]


def test_retry_delays_must_be_ordered() -> None:
    with pytest.raises(ConfigurationError, match="retry_base_delay"):
        load_settings(**BASE, retry_base_delay=10, retry_max_delay=1)


def test_malformed_tag_json_is_rejected() -> None:
    with pytest.raises(ConfigurationError):
        load_settings(**BASE, node_tags="[not json")


def test_missing_required_values_name_the_environment_variables() -> None:
    with pytest.raises(ConfigurationError) as caught:
        load_settings(_env_file=None)
    text = str(caught.value)
    assert "COORDINATOR_URL" in text
    assert "JOIN_TOKEN" in text


def test_loopback_names_are_allowed() -> None:
    assert settings(health_host="localhost").health_host == "localhost"
    assert settings(health_host="::1").health_host == "::1"
