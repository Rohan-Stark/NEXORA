import argparse
import asyncio
import json
import signal
import sys
from collections.abc import Sequence

from nexora_agent import __version__
from nexora_agent.app.application import EXIT_FAILURE, AgentApplication
from nexora_agent.app.container import build_container
from nexora_agent.config.settings import AgentSettings, load_settings
from nexora_agent.exceptions import AgentError, ConfigurationError
from nexora_agent.logging.logger import configure_logging, get_logger
from nexora_agent.state.node_state import render_transition_docs

EXIT_CONFIGURATION = 2


def _install_signal_handlers(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> list[int]:
    """Request a graceful stop on SIGINT/SIGTERM (and Ctrl+Break on Windows)."""
    installed: list[int] = []
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            loop.add_signal_handler(number, stop.set)
        except NotImplementedError:
            # Windows event loops cannot watch signals; the handler hops back onto the loop thread.
            signal.signal(number, lambda _signum, _frame: loop.call_soon_threadsafe(stop.set))
        installed.append(int(number))
    return installed


def _remove_signal_handlers(loop: asyncio.AbstractEventLoop, installed: list[int]) -> None:
    for number in installed:
        try:
            loop.remove_signal_handler(number)
        except NotImplementedError:
            signal.signal(number, signal.SIG_DFL)


async def run_agent(settings: AgentSettings, stop: asyncio.Event | None = None) -> int:
    """Run one agent until a stop signal or a fatal error; returns the process exit code."""
    stop = stop or asyncio.Event()
    installed = _install_signal_handlers(asyncio.get_running_loop(), stop)
    application = AgentApplication(build_container(settings))
    log = get_logger(__name__)
    try:
        return await application.run(stop)
    except AgentError as error:
        log.error("agent.failed", error_code=error.code, message=error.message)
        return EXIT_FAILURE
    finally:
        _remove_signal_handlers(asyncio.get_running_loop(), installed)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="nexora-agent", description="Nexora node agent")
    parser.add_argument("--env-file", help="read settings from this dotenv file as well")
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    parser.add_argument(
        "--print-state-docs",
        action="store_true",
        help="print the generated runtime state machine documentation and exit",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.version:
        sys.stdout.write(f"nexora-agent {__version__}\n")
        return 0
    if args.print_state_docs:
        sys.stdout.write(render_transition_docs())
        return 0
    try:
        settings = load_settings(_env_file=args.env_file) if args.env_file else load_settings()
    except ConfigurationError as error:
        sys.stderr.write(json.dumps({"error": error.to_dict()}) + "\n")
        return EXIT_CONFIGURATION
    configure_logging(settings.log_level)
    try:
        return asyncio.run(run_agent(settings))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
