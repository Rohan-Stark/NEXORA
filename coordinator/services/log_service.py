import uuid
from typing import Any

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.core.exceptions import InvalidStateTransition, ValidationFailed
from nexora_coordinator.database.unit_of_work import UnitOfWorkFactory
from nexora_coordinator.domain.enums import (
    ACTIVE_TASK_STATUSES,
    TERMINAL_TASK_STATUSES,
    LogLevel,
    LogStream,
    levels_at_or_above,
)
from nexora_coordinator.domain.readmodels import LogEntryData, LogIngestOutcome, LogPageData
from nexora_coordinator.events.types import LogsTruncated
from nexora_coordinator.schemas.logs import LogBatchRequest, LogEntryIn
from nexora_coordinator.services.task_service import TaskService

TRUNCATION_MARKER = "...[truncated]"
LIMIT_MESSAGE = "log limit reached: further output for this task is dropped"


def truncate_message(message: str, max_bytes: int) -> str:
    """Cut a message to at most max_bytes of UTF-8, ending with a visible marker."""
    encoded = message.encode()
    if len(encoded) <= max_bytes:
        return message
    keep = max_bytes - len(TRUNCATION_MARKER.encode())
    return encoded[:keep].decode(errors="ignore") + TRUNCATION_MARKER


class LogService:
    """Persists agent log batches idempotently within per-task limits and serves them back."""

    def __init__(
        self, uow_factory: UnitOfWorkFactory, tasks: TaskService, settings: Settings, clock: Clock
    ) -> None:
        self._uow_factory = uow_factory
        self._tasks = tasks
        self._settings = settings
        self._clock = clock

    async def create_logs(
        self, task_id: uuid.UUID, node_id: uuid.UUID, request: LogBatchRequest
    ) -> LogIngestOutcome:
        settings = self._settings
        if len(request.entries) > settings.logs_batch_max_entries:
            raise ValidationFailed(
                field="entries",
                problem=f"at most {settings.logs_batch_max_entries} entries per batch",
            )
        now = self._clock.now()
        attempt = request.attempt
        async with self._uow_factory() as uow:
            # The task row lock serialises ingestion per task so the cap tally stays exact.
            task = await self._tasks.load(uow, task_id, for_update=True)
            self._tasks.authorize_report(task, node_id, attempt)
            late_ok = (
                task.status in TERMINAL_TASK_STATUSES
                and task.completed_at is not None
                and (now - task.completed_at).total_seconds() <= settings.logs_late_grace_seconds
            )
            if task.status not in ACTIVE_TASK_STATUSES and not late_ok:
                raise InvalidStateTransition(task.status.value)

            unique: dict[int, LogEntryIn] = {}
            for entry in request.entries:
                unique.setdefault(entry.seq, entry)
            in_batch_repeats = len(request.entries) - len(unique)
            stored = await uow.task_logs.existing_seqs(task.id, attempt, unique.keys())
            if task.log_truncated:
                return LogIngestOutcome(
                    0, in_batch_repeats + len(stored), len(unique) - len(stored), True
                )

            fresh = sorted(
                (e for seq, e in unique.items() if seq not in stored), key=lambda e: e.seq
            )
            room_entries = settings.logs_entries_per_task_max - task.log_entry_count
            room_bytes = settings.logs_bytes_per_task_max - task.log_byte_count

            rows: list[dict[str, Any]] = []
            used_bytes = 0
            for entry in fresh:
                message = truncate_message(entry.message, settings.logs_message_max_bytes)
                size = len(message.encode())
                if len(rows) >= room_entries or used_bytes + size > room_bytes:
                    break
                used_bytes += size
                rows.append(
                    {
                        "task_id": task.id,
                        "attempt": attempt,
                        "seq": entry.seq,
                        "level": entry.level,
                        "stream": entry.stream,
                        "message": message,
                        "logged_at": entry.timestamp,
                        "received_at": now,
                    }
                )
            dropped = len(fresh) - len(rows)
            inserted = await uow.task_logs.insert_new(rows)
            accepted = len(inserted)
            stored_bytes = sum(len(r["message"].encode()) for r in rows if r["seq"] in inserted)

            entries_total = task.log_entry_count + accepted
            bytes_total = task.log_byte_count + stored_bytes
            cap_reached = (
                dropped > 0
                or entries_total >= settings.logs_entries_per_task_max
                or bytes_total >= settings.logs_bytes_per_task_max
            )
            marker_entries = 0
            marker_bytes = 0
            if cap_reached:
                marker_seq = (await uow.task_logs.max_seq(task.id, attempt) or 0) + 1
                marker_added = await uow.task_logs.insert_new(
                    [
                        {
                            "task_id": task.id,
                            "attempt": attempt,
                            "seq": marker_seq,
                            "level": LogLevel.WARNING,
                            "stream": LogStream.SYSTEM,
                            "message": LIMIT_MESSAGE,
                            "logged_at": now,
                            "received_at": now,
                        }
                    ]
                )
                marker_entries = len(marker_added)
                marker_bytes = len(LIMIT_MESSAGE.encode()) * marker_entries
                uow.add_event(LogsTruncated(task.id, attempt))
            await self._tasks.add_log_tally(
                uow,
                task.id,
                entries=accepted + marker_entries,
                byte_count=stored_bytes + marker_bytes,
                truncated=cap_reached,
            )
            await uow.commit()
        return LogIngestOutcome(accepted, len(stored) + in_batch_repeats, dropped, cap_reached)

    async def get_logs(
        self,
        task_id: uuid.UUID,
        scope: str,
        *,
        attempt: int | None,
        after_seq: int,
        limit: int,
        min_level: LogLevel,
        stream: LogStream | None,
    ) -> LogPageData:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            task = await self._tasks.load(uow, task_id, scope=scope)
            if attempt is None:
                attempt = await uow.task_logs.latest_attempt(task.id) or max(task.attempt, 1)
            rows = await uow.task_logs.page(
                task.id,
                attempt,
                after_seq=after_seq,
                limit=limit,
                levels=levels_at_or_above(min_level),
                stream=stream,
            )
        complete = (
            task.status in TERMINAL_TASK_STATUSES
            and task.completed_at is not None
            and (now - task.completed_at).total_seconds() > self._settings.logs_late_grace_seconds
        )
        return LogPageData(
            task_id=task.id,
            attempt=attempt,
            entries=[
                LogEntryData(r.seq, r.level.value, r.stream.value, r.message, r.logged_at)
                for r in rows
            ],
            next_after_seq=rows[-1].seq if rows else after_seq,
            truncated=task.log_truncated,
            complete=complete,
        )
