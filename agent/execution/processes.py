import contextlib

import psutil


def kill_process_tree(pid: int, grace_seconds: float) -> None:
    """Terminate a process and all its descendants, escalating to kill after the grace period.

    Blocking: call it from a worker thread.
    """
    try:
        parent = psutil.Process(pid)
        victims = [*parent.children(recursive=True), parent]
    except psutil.NoSuchProcess:
        return
    for victim in victims:
        with contextlib.suppress(psutil.Error):
            victim.terminate()
    _, alive = psutil.wait_procs(victims, timeout=grace_seconds)
    for survivor in alive:
        with contextlib.suppress(psutil.Error):
            survivor.kill()
    psutil.wait_procs(alive, timeout=grace_seconds)


def is_same_process(pid: int, create_time: float) -> bool:
    """True when `pid` is alive and is the process that started at `create_time` (guards pid reuse)."""
    try:
        return bool(abs(psutil.Process(pid).create_time() - create_time) < 1.0)
    except psutil.Error:
        return False
