import io
import json
import logging
from collections.abc import Iterator

import pytest

from nexora_coordinator.core.logger import (
    REDACTED,
    bind_correlation_id,
    bind_log_context,
    clear_log_context,
    configure_logging,
    get_correlation_id,
    get_logger,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def stream() -> Iterator[io.StringIO]:
    buffer = io.StringIO()
    configure_logging("DEBUG", "9.9.9", stream=buffer)
    yield buffer
    clear_log_context()


def lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


def test_records_are_single_line_json_with_required_fields(stream: io.StringIO) -> None:
    bind_correlation_id("req-123")
    get_logger("test").info("node.registered", node_id="n1")
    (record,) = lines(stream)
    assert record["event"] == "node.registered"
    assert record["level"] == "info"
    assert record["service"] == "coordinator"
    assert record["version"] == "9.9.9"
    assert record["correlation_id"] == "req-123"
    assert record["node_id"] == "n1"
    timestamp = str(record["timestamp"])
    assert timestamp.endswith("Z")
    assert len(timestamp.split(".")[1]) == 4  # milliseconds plus the Z suffix


def test_correlation_id_round_trip_and_reset() -> None:
    bind_correlation_id("abc")
    assert get_correlation_id() == "abc"
    bind_correlation_id("def")
    assert get_correlation_id() == "def"
    clear_log_context()
    assert get_correlation_id() is None


def test_bound_context_appears_on_records(stream: io.StringIO) -> None:
    bind_correlation_id("c1")
    bind_log_context(node_id="n-7")
    get_logger("test").warning("x")
    (record,) = lines(stream)
    assert record["node_id"] == "n-7"
    assert record["level"] == "warning"


def test_sensitive_fields_are_redacted_even_when_nested(stream: io.StringIO) -> None:
    get_logger("test").info(
        "auth.debug",
        token="dmn_secret",
        headers={"Authorization": "Bearer abc", "accept": "json"},
        items=[{"password": "p"}],
    )
    (record,) = lines(stream)
    assert record["token"] == REDACTED
    assert record["headers"] == {"Authorization": REDACTED, "accept": "json"}
    assert record["items"] == [{"password": REDACTED}]
    assert "dmn_secret" not in stream.getvalue()


def test_exceptions_are_rendered_once_with_a_traceback(stream: io.StringIO) -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        get_logger("test").exception("job.failed")
    (record,) = lines(stream)
    assert record["level"] == "error"
    assert "ValueError: boom" in str(record["exception"])


def test_standard_library_loggers_use_the_same_json_format(stream: io.StringIO) -> None:
    logging.getLogger("third.party").warning("from stdlib")
    (record,) = lines(stream)
    assert record["event"] == "from stdlib"
    assert record["service"] == "coordinator"


def test_level_filters_records(stream: io.StringIO) -> None:
    configure_logging("ERROR", "1", stream=stream)
    get_logger("test").info("quiet")
    get_logger("test").error("loud")
    assert [r["event"] for r in lines(stream)] == ["loud"]
