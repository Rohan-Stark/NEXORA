import json
from pathlib import Path

import pytest

from nexora_agent import __version__
from nexora_agent.main import build_parser, main

pytestmark = pytest.mark.unit


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"nexora-agent {__version__}"


def test_state_documentation_flag_prints_the_generated_document(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--print-state-docs"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# Agent runtime state machine")
    assert "```mermaid" in out


def test_missing_configuration_exits_with_code_2_and_a_structured_error(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "COORDINATOR_URL",
        "JOIN_TOKEN",
        "NEXORA_AGENT_COORDINATOR_URL",
        "NEXORA_AGENT_JOIN_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    assert main([]) == 2
    error = json.loads(capsys.readouterr().err)["error"]
    assert error["code"] == "configuration_invalid"
    assert {item["field"] for item in error["context"]["problems"]} >= {
        "NEXORA_AGENT_COORDINATOR_URL",
        "NEXORA_AGENT_JOIN_TOKEN",
    }


def test_settings_can_come_from_an_env_file_and_are_still_validated(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "COORDINATOR_URL",
        "JOIN_TOKEN",
        "NEXORA_AGENT_COORDINATOR_URL",
        "NEXORA_AGENT_JOIN_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / "agent.env"
    env_file.write_text(
        "COORDINATOR_URL=ftp://wrong\nJOIN_TOKEN=dmj_0123456789abcdef\n", encoding="utf-8"
    )
    assert main(["--env-file", str(env_file)]) == 2
    problems = json.loads(capsys.readouterr().err)["error"]["context"]["problems"]
    assert [p["field"] for p in problems] == ["NEXORA_AGENT_COORDINATOR_URL"]
    assert "http" in problems[0]["problem"]


def test_unknown_flags_are_rejected_by_the_parser() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--nope"])
