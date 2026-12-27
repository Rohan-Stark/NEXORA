from enum import StrEnum


class NodeStatus(StrEnum):
    ONLINE = "online"
    BUSY = "busy"
    OFFLINE = "offline"


class OsType(StrEnum):
    WINDOWS = "windows"
    LINUX = "linux"
    MACOS = "macos"


class Arch(StrEnum):
    X86_64 = "x86_64"
    ARM64 = "arm64"


class TaskStatus(StrEnum):
    CREATED = "created"
    QUEUED = "queued"
    ASSIGNED = "assigned"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"


ACTIVE_TASK_STATUSES = frozenset({TaskStatus.ASSIGNED, TaskStatus.RUNNING})
TERMINAL_TASK_STATUSES = frozenset({TaskStatus.SUCCESS, TaskStatus.FAILED})


class TaskType(StrEnum):
    CONTAINER = "container"


class TerminationReason(StrEnum):
    EXITED = "exited"
    OOM_KILLED = "oom_killed"
    TIMEOUT = "timeout"
    IMAGE_PULL_FAILED = "image_pull_failed"
    START_FAILED = "start_failed"
    LOST = "lost"


# Reasons an agent may report from the `assigned` state because the container never ran.
START_FAILURE_REASONS = frozenset(
    {TerminationReason.IMAGE_PULL_FAILED, TerminationReason.START_FAILED}
)


class FailureCategory(StrEnum):
    """The execution plane's classification of why an execution failed (DM-0039)."""

    IMAGE_PULL = "image_pull"
    CONTAINER_STARTUP = "container_startup"
    EXECUTION = "execution"
    TIMEOUT = "timeout"
    OOM = "oom"
    NODE = "node"
    COMMUNICATION = "communication"


class LogLevel(StrEnum):
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

    @property
    def rank(self) -> int:
        return _LOG_LEVEL_ORDER.index(self)


_LOG_LEVEL_ORDER = [LogLevel.DEBUG, LogLevel.INFO, LogLevel.WARNING, LogLevel.ERROR]


def levels_at_or_above(minimum: LogLevel) -> list[LogLevel]:
    return [level for level in LogLevel if level.rank >= minimum.rank]


class LogStream(StrEnum):
    STDOUT = "stdout"
    STDERR = "stderr"
    SYSTEM = "system"


class TaskEventReason(StrEnum):
    SUBMITTED = "submitted"
    ENQUEUED = "enqueued"
    PLACED = "placed"
    STARTED = "started"
    COMPLETED = "completed"
    FAILED = "failed"
    NODE_LOST = "node_lost"


class PlacementOutcome(StrEnum):
    PLACED = "placed"
    UNSCHEDULABLE = "unschedulable"


class ScheduleTrigger(StrEnum):
    SCHEDULE = "schedule"
    RESCHEDULE = "reschedule"


class SchedulerEventType(StrEnum):
    PLACEMENT_SELECTED = "placement_selected"
    PLACEMENT_FAILED = "placement_failed"
    FAILOVER_TRIGGERED = "failover_triggered"
    TASK_REASSIGNED = "task_reassigned"


class InviteStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    REVOKED = "revoked"
    EXPIRED = "expired"
