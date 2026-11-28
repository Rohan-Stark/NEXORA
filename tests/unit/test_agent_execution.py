import asyncio
import io
import json
import sys
import textwrap
from pathlib import Path
from uuid import uuid4

import psutil
import pytest

from nexora_agent.exceptions import (
    AgentError,
    ApiError,
    AuthenticationRejected,
    CoordinatorUnavailable,
    ExecutionFailure,
    HeartbeatFailure,
    RegistrationFailure,
    TaskValidationFailure,
)
from nexora_agent.execution import (
    CommandKind,
    ExecutionContext,
    LocalExecutionEngine,
    TerminationReason,
    build_environment,
    plan_launch,
)
from nexora_agent.execution.processes import is_same_process, kill_process_tree
from nexora_agent.execution.result import ExecutionResult, clip_message, normalize_exit_code
from nexora_agent.logging import (
    LogStream,
    bind_log_context,
    bind_request_id,
    bind_task,
    clear_log_context,
    configure_logging,
    get_logger,
)

pytestmark = pytest.mark.unit

PY = sys.executable
WINDOWS = sys.platform == "win32"


# -- Structured exceptions and logging --------------------------------------------------------


def test_exceptions_are_structured() -> None:
    error = HeartbeatFailure("lost", cause="coordinator_unavailable", attempt=3)
    assert error.to_dict() == {
        "code": "heartbeat_failed",
        "message": "lost",
        "retryable": True,
        "context": {"cause": "coordinator_unavailable", "attempt": 3},
    }
    assert not RegistrationFailure("no").retryable
    assert CoordinatorUnavailable("down").retryable
    assert not TaskValidationFailure("bad", field="command").retryable
    assert ExecutionFailure("nope").code == "execution_failed"
    assert all(
        issubclass(cls, AgentError)
        for cls in (ApiError, AuthenticationRejected, CoordinatorUnavailable, HeartbeatFailure)
    )


def test_api_error_exposes_status_and_correlation() -> None:
    error = ApiError("rejected", status_code=409, error_code="invalid_state", correlation_id="c-1")
    assert (error.status_code, error.error_code, error.correlation_id) == (
        409,
        "invalid_state",
        "c-1",
    )
    assert error.to_dict()["context"]["status_code"] == 409
    assert AuthenticationRejected("x", status_code=401).code == "authentication_rejected"


def test_error_code_and_retry_can_be_overridden_per_instance() -> None:
    error = AgentError("custom", code="special", retryable=True)
    assert (error.code, error.retryable) == ("special", True)
    assert AgentError("plain").code == "agent_error"


def _log_lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


def test_log_records_are_json_with_the_required_context_fields() -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream)
    clear_log_context()
    get_logger("test").info("something.happened", detail=1)
    (record,) = _log_lines(stream)
    assert record["event"] == "something.happened"
    assert record["level"] == "info"
    assert record["service_name"] == "nexora-agent"
    assert str(record["timestamp"]).endswith("Z")
    for field in ("node_id", "node_name", "task_id", "request_id"):
        assert field in record
        assert record[field] is None


def test_bound_context_appears_on_records_and_request_id_is_scoped() -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream)
    clear_log_context()
    bind_log_context(node_id="n-1", node_name="box")
    bind_task("t-1", 2)
    with bind_request_id("r-1"):
        get_logger("test").warning("inside")
    get_logger("test").warning("outside")
    inside, outside = _log_lines(stream)
    assert (inside["node_id"], inside["node_name"], inside["task_id"], inside["request_id"]) == (
        "n-1",
        "box",
        "t-1",
        "r-1",
    )
    assert inside["attempt"] == 2
    assert outside["request_id"] is None
    clear_log_context()


def test_secrets_are_redacted_even_when_logged_by_mistake() -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream)
    get_logger("test").info(
        "leak",
        node_token="dmn_secret",
        nested={"Authorization": "Bearer x", "ok": 1},
        items=[{"password": "p"}],
    )
    (record,) = _log_lines(stream)
    assert record["node_token"] == "[redacted]"
    assert record["nested"] == {"Authorization": "[redacted]", "ok": 1}
    assert record["items"] == [{"password": "[redacted]"}]
    assert "dmn_secret" not in stream.getvalue()


def test_level_filtering_and_exception_rendering() -> None:
    stream = io.StringIO()
    configure_logging("WARNING", stream)
    log = get_logger("test")
    log.info("hidden")
    try:
        raise ValueError("boom")
    except ValueError:
        log.exception("visible")
    (record,) = _log_lines(stream)
    assert record["event"] == "visible"
    assert "ValueError: boom" in str(record["exception"])


# -- Command planning -------------------------------------------------------------------------


def test_single_string_is_a_shell_command_line() -> None:
    plan = plan_launch(["echo hello && echo again"])
    assert plan.kind is CommandKind.SHELL
    assert plan.shell_line == "echo hello && echo again"
    assert plan.argv is None


def test_single_bare_word_is_run_through_the_shell_too() -> None:
    assert plan_launch(["hostname"]).kind is CommandKind.SHELL


@pytest.mark.parametrize("name", ["python", "python3", "py"])
def test_python_commands_use_the_agent_interpreter(name: str) -> None:
    plan = plan_launch([name, "-c", "print(1)"], python="/opt/agent/python")
    assert plan.kind is CommandKind.PYTHON
    assert plan.argv == ("/opt/agent/python", "-c", "print(1)")


def test_python_script_is_run_with_the_interpreter() -> None:
    plan = plan_launch(["jobs/run.py", "--fast"], python="/opt/py")
    assert plan.kind is CommandKind.SCRIPT
    assert plan.argv == ("/opt/py", "jobs/run.py", "--fast")


@pytest.mark.parametrize(
    ("command", "platform", "prefix"),
    [
        (["run.sh", "a"], "linux", ("/bin/sh",)),
        (["run.sh"], "darwin", ("/bin/sh",)),
        (["run.ps1"], "win32", ("powershell", "-NoProfile")),
        (["run.ps1"], "linux", ("pwsh", "-NoProfile")),
        (["run.bat"], "win32", ("cmd.exe", "/d", "/c")),
        (["RUN.CMD", "x"], "win32", ("cmd.exe", "/d", "/c")),
    ],
)
def test_script_extensions_select_their_interpreter(
    command: list[str], platform: str, prefix: tuple[str, ...]
) -> None:
    plan = plan_launch(command, platform=platform)
    assert plan.kind is CommandKind.SCRIPT
    assert plan.argv is not None
    assert plan.argv[: len(prefix)] == prefix
    assert plan.argv[-len(command) :] == tuple(command)


@pytest.mark.parametrize(("command", "platform"), [(["run.sh"], "win32"), (["run.bat"], "linux")])
def test_scripts_without_an_interpreter_here_fall_back_to_the_shell(
    command: list[str], platform: str
) -> None:
    assert plan_launch(command, platform=platform).kind is CommandKind.SHELL


def test_argument_vectors_run_without_a_shell() -> None:
    plan = plan_launch(["git", "status", "--short"])
    assert plan.kind is CommandKind.PROGRAM
    assert plan.argv == ("git", "status", "--short")
    assert plan.shell_line is None


def test_a_command_line_with_spaces_is_not_mistaken_for_a_script() -> None:
    assert plan_launch(["python run.py"]).kind is CommandKind.SHELL


def test_empty_command_is_rejected() -> None:
    with pytest.raises(ValueError, match="required"):
        plan_launch([])


# -- Environment -----------------------------------------------------------------------------


def test_environment_scrubs_host_secrets_and_marks_the_task() -> None:
    host = {
        "PATH": "/bin",
        "HOME": "/home/a",
        "JOIN_TOKEN": "s",
        "GITHUB_TOKEN": "s",
        "AWS_SECRET_ACCESS_KEY": "s",
        "DB_PASSWORD": "s",
        "MY_API_KEY": "s",
        "NEXORA_AGENT_COORDINATOR_URL": "u",
        "nexora_lower": "x",
    }
    env = build_environment(
        host,
        {"MODE": "fast", "API_TOKEN": "task-owned"},
        task_id="t-1",
        attempt=3,
        kind=CommandKind.PROGRAM,
    )
    assert env["PATH"] == "/bin"
    assert env["HOME"] == "/home/a"
    assert env["MODE"] == "fast"
    assert env["API_TOKEN"] == "task-owned"  # the task's own variables are never filtered
    for leaked in (
        "JOIN_TOKEN",
        "GITHUB_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "DB_PASSWORD",
        "MY_API_KEY",
        "NEXORA_AGENT_COORDINATOR_URL",
        "nexora_lower",
    ):
        assert leaked not in env
    assert (env["NEXORA_TASK_ID"], env["NEXORA_ATTEMPT"]) == ("t-1", "3")
    assert "PYTHONUNBUFFERED" not in env


def test_python_tasks_get_unbuffered_utf8_output() -> None:
    env = build_environment({}, {}, task_id="t", attempt=1, kind=CommandKind.PYTHON)
    assert env["PYTHONUNBUFFERED"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8"
    own = build_environment(
        {}, {"PYTHONUNBUFFERED": "0"}, task_id="t", attempt=1, kind=CommandKind.PYTHON
    )
    assert own["PYTHONUNBUFFERED"] == "0"


# -- Result helpers -------------------------------------------------------------------------


def test_unsigned_windows_exit_codes_become_int32() -> None:
    assert normalize_exit_code(0xC0000005) == -1073741819
    assert normalize_exit_code(3) == 3
    assert normalize_exit_code(-9) == -9
    assert normalize_exit_code(2**31 - 1) == 2**31 - 1


def test_error_messages_are_clipped_on_a_character_boundary() -> None:
    clipped = clip_message("é" * 3000, 2048)
    assert len(clipped.encode()) <= 2048
    assert clip_message("short") == "short"


def test_result_success_and_structure() -> None:
    ok = ExecutionResult(
        termination_reason=TerminationReason.EXITED, exit_code=0, duration_seconds=1.0
    )
    assert ok.success
    assert not ExecutionResult(termination_reason=TerminationReason.EXITED, exit_code=2).success
    assert not ExecutionResult(termination_reason=TerminationReason.TIMEOUT).success
    failed = ExecutionResult.start_failure("x" * 5000)
    assert failed.termination_reason is TerminationReason.START_FAILED
    assert failed.error_message is not None and len(failed.error_message.encode()) <= 2048
    dumped = ok.model_dump(mode="json")
    assert {"termination_reason", "exit_code", "duration_seconds", "stdout", "stderr"} <= set(
        dumped
    )


# -- Real process execution ---------------------------------------------------------------


class Collector:
    def __init__(self) -> None:
        self.lines: list[tuple[LogStream, str]] = []

    def write(self, stream: LogStream, text: str) -> None:
        self.lines.append((stream, text))


def make_context(
    tmp_path: Path,
    command: list[str],
    *,
    timeout: float = 20.0,
    environment: dict[str, str] | None = None,
    sink: Collector | None = None,
) -> ExecutionContext:
    return ExecutionContext(
        task_id=uuid4(),
        attempt=1,
        command=tuple(command),
        environment=environment or {},
        timeout_seconds=timeout,
        working_dir=tmp_path / "work",
        output=sink,
    )


async def test_shell_command_succeeds_and_captures_stdout(tmp_path: Path) -> None:
    sink = Collector()
    result = await LocalExecutionEngine().execute(
        make_context(tmp_path, ["echo hello world"], sink=sink)
    )
    assert result.success
    assert result.termination_reason is TerminationReason.EXITED
    assert result.exit_code == 0
    assert result.stdout.strip() == "hello world"
    assert result.stderr == ""
    assert result.duration_seconds is not None and result.duration_seconds >= 0
    assert result.started_at is not None
    assert sink.lines == [(LogStream.STDOUT, "hello world")]


async def test_python_command_captures_both_streams_and_exit_code(tmp_path: Path) -> None:
    sink = Collector()
    code = "import sys; print('to-out'); print('to-err', file=sys.stderr); sys.exit(7)"
    result = await LocalExecutionEngine().execute(
        make_context(tmp_path, ["python", "-c", code], sink=sink)
    )
    assert not result.success
    assert (result.termination_reason, result.exit_code) == (TerminationReason.EXITED, 7)
    assert result.stdout.strip() == "to-out"
    assert result.stderr.strip() == "to-err"
    assert (LogStream.STDOUT, "to-out") in sink.lines
    assert (LogStream.STDERR, "to-err") in sink.lines


async def test_script_files_run_with_arguments_and_working_directory(tmp_path: Path) -> None:
    script = tmp_path / "job.py"
    script.write_text(
        textwrap.dedent(
            """
            import os, sys
            print("args=" + ",".join(sys.argv[1:]))
            print("cwd=" + os.path.basename(os.getcwd()))
            print("task=" + os.environ["NEXORA_TASK_ID"][:8])
            """
        ),
        encoding="utf-8",
    )
    context = make_context(tmp_path, [str(script), "a", "b"])
    result = await LocalExecutionEngine().execute(context)
    assert result.success, result.stderr
    assert "args=a,b" in result.stdout
    assert "cwd=work" in result.stdout
    assert f"task={str(context.task_id)[:8]}" in result.stdout


@pytest.mark.skipif(not WINDOWS, reason="batch scripts need cmd.exe")
async def test_batch_scripts_run_on_windows(tmp_path: Path) -> None:
    script = tmp_path / "job.bat"
    script.write_text("@echo off\r\necho batch %1\r\nexit /b 4\r\n", encoding="ascii")
    result = await LocalExecutionEngine().execute(make_context(tmp_path, [str(script), "x"]))
    assert result.exit_code == 4
    assert "batch x" in result.stdout


@pytest.mark.skipif(WINDOWS, reason="shell scripts need /bin/sh")
async def test_shell_scripts_run_on_posix(tmp_path: Path) -> None:
    script = tmp_path / "job.sh"
    script.write_text("#!/bin/sh\necho shell $1\nexit 4\n", encoding="ascii")
    result = await LocalExecutionEngine().execute(make_context(tmp_path, [str(script), "x"]))
    assert result.exit_code == 4
    assert "shell x" in result.stdout


async def test_task_environment_is_passed_and_host_secrets_are_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JOIN_TOKEN", "must-not-leak")
    monkeypatch.setenv("VISIBLE_SETTING", "yes")
    code = "import os; print(os.environ.get('MODE'), os.environ.get('JOIN_TOKEN'), os.environ.get('VISIBLE_SETTING'))"
    result = await LocalExecutionEngine().execute(
        make_context(tmp_path, ["python", "-c", code], environment={"MODE": "fast"})
    )
    assert result.stdout.strip() == "fast None yes"


async def test_timeout_kills_the_whole_process_tree(tmp_path: Path) -> None:
    code = textwrap.dedent(
        f"""
        import subprocess, sys, time
        child = subprocess.Popen([{PY!r}, "-c", "import time; time.sleep(60)"])
        print(child.pid, flush=True)
        time.sleep(60)
        """
    )
    started = asyncio.get_running_loop().time()
    result = await LocalExecutionEngine(kill_grace_seconds=2).execute(
        make_context(tmp_path, ["python", "-c", code], timeout=1.5)
    )
    assert asyncio.get_running_loop().time() - started < 15
    assert result.termination_reason is TerminationReason.TIMEOUT
    assert result.exit_code is None
    assert result.error_message is not None and "timeout" in result.error_message
    assert result.duration_seconds is not None and result.duration_seconds >= 1.4
    grandchild = int(result.stdout.strip().splitlines()[0])
    for _ in range(40):
        if not psutil.pid_exists(grandchild):
            break
        await asyncio.sleep(0.1)
    assert not psutil.pid_exists(grandchild)


@pytest.mark.parametrize(
    ("command", "needle"),
    [
        (["definitely-not-a-real-binary-xyz", "--flag"], "command not found"),
        (["missing_script_xyz.py"], "exited"),  # the interpreter starts, the script is missing
    ],
)
async def test_unstartable_or_failing_commands_are_reported(
    tmp_path: Path, command: list[str], needle: str
) -> None:
    result = await LocalExecutionEngine().execute(make_context(tmp_path, command))
    if needle == "command not found":
        assert result.termination_reason is TerminationReason.START_FAILED
        assert result.exit_code is None
        assert result.duration_seconds is None
        assert result.error_message is not None and needle in result.error_message
    else:
        assert result.termination_reason is TerminationReason.EXITED
        assert result.exit_code not in (0, None)
        assert "No such file" in result.stderr or "can't open" in result.stderr


async def test_start_raises_a_structured_failure_for_the_runtime(tmp_path: Path) -> None:
    with pytest.raises(ExecutionFailure) as caught:
        await LocalExecutionEngine().start(make_context(tmp_path, ["no-such-binary-xyz", "x"]))
    assert caught.value.code == "command_not_found"


async def test_empty_command_is_a_start_failure(tmp_path: Path) -> None:
    result = await LocalExecutionEngine().execute(make_context(tmp_path, []))
    assert result.termination_reason is TerminationReason.START_FAILED


async def test_directory_as_command_is_a_permission_or_spawn_failure(tmp_path: Path) -> None:
    directory = tmp_path / "adir"
    directory.mkdir()
    result = await LocalExecutionEngine().execute(make_context(tmp_path, [str(directory), "arg"]))
    assert result.termination_reason is TerminationReason.START_FAILED
    assert result.error_message


async def test_stop_terminates_a_running_command_and_notes_the_reason(tmp_path: Path) -> None:
    engine = LocalExecutionEngine(kill_grace_seconds=2)
    running = await engine.start(
        make_context(tmp_path, ["python", "-c", "import time; time.sleep(60)"])
    )
    assert running.handle.startswith("local:")
    assert running.pid is not None and psutil.pid_exists(running.pid)
    assert running.create_time is not None and is_same_process(running.pid, running.create_time)
    await asyncio.sleep(0.3)
    await running.stop("stale_attempt")
    result = await running.wait()
    assert result.termination_reason is TerminationReason.EXITED
    assert result.error_message == "stopped: stale_attempt"
    assert not psutil.pid_exists(running.pid)


async def test_wait_can_be_called_again_and_stop_after_exit_is_harmless(tmp_path: Path) -> None:
    running = await LocalExecutionEngine().start(make_context(tmp_path, ["echo done"]))
    first = await running.wait()
    second = await running.wait()
    assert first == second
    await running.stop("late")


async def test_output_without_trailing_newline_and_long_lines_are_delivered(tmp_path: Path) -> None:
    sink = Collector()
    code = "import sys; sys.stdout.write('x' * 20000); sys.stdout.write('\\ntail')"
    result = await LocalExecutionEngine().execute(
        make_context(tmp_path, ["python", "-c", code], sink=sink)
    )
    assert result.success
    texts = [text for _, text in sink.lines]
    assert sum(len(t) for t in texts[:-1]) == 20000
    assert max(len(t) for t in texts) <= 8192
    assert texts[-1] == "tail"


async def test_invalid_utf8_is_replaced_not_fatal(tmp_path: Path) -> None:
    code = "import sys; sys.stdout.buffer.write(b'ok \\xff\\xfe end\\n')"
    result = await LocalExecutionEngine().execute(make_context(tmp_path, ["python", "-c", code]))
    assert result.success
    assert result.stdout.startswith("ok ")
    assert result.stdout.rstrip().endswith("end")


async def test_captured_output_keeps_the_tail_and_flags_truncation(tmp_path: Path) -> None:
    code = "for i in range(500): print(f'line-{i:04d}')"
    result = await LocalExecutionEngine(capture_bytes=200).execute(
        make_context(tmp_path, ["python", "-c", code])
    )
    assert result.success
    assert result.stdout_truncated
    assert len(result.stdout.encode()) <= 200
    assert "line-0499" in result.stdout
    assert "line-0000" not in result.stdout


async def test_capture_can_be_disabled_while_streaming_continues(tmp_path: Path) -> None:
    sink = Collector()
    result = await LocalExecutionEngine(capture_bytes=0).execute(
        make_context(tmp_path, ["echo streamed"], sink=sink)
    )
    assert result.stdout == ""
    assert result.stdout_truncated
    assert sink.lines == [(LogStream.STDOUT, "streamed")]


async def test_a_failing_sink_never_breaks_execution(tmp_path: Path) -> None:
    class Broken:
        def write(self, stream: LogStream, text: str) -> None:
            raise RuntimeError("sink exploded")

    result = await LocalExecutionEngine().execute(
        ExecutionContext(uuid4(), 1, ("echo ok",), {}, 20.0, tmp_path / "work", Broken())
    )
    assert result.success
    assert result.stdout.strip() == "ok"


@pytest.mark.skipif(not WINDOWS, reason="unsigned exit codes are a Windows behaviour")
async def test_windows_crash_codes_are_reported_as_int32(tmp_path: Path) -> None:
    result = await LocalExecutionEngine().execute(
        make_context(
            tmp_path,
            ["python", "-c", "import ctypes; ctypes.windll.kernel32.ExitProcess(0xC0000005)"],
        )
    )
    assert result.exit_code == -1073741819


def test_process_helpers_tolerate_missing_processes() -> None:
    kill_process_tree(2**22 + 12345, 0.1)
    assert not is_same_process(2**22 + 12345, 0.0)
