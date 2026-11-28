from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StringConstraints

from nexora_coordinator.domain.enums import LogLevel, LogStream
from nexora_coordinator.domain.readmodels import LogIngestOutcome, LogPageData
from nexora_coordinator.schemas.common import (
    Integer,
    RequestModel,
    ResponseModel,
    UtcDatetime,
)


class LogEntryIn(RequestModel):
    seq: Annotated[Integer, Field(ge=0, le=2**63 - 2)]
    level: LogLevel
    stream: LogStream
    message: Annotated[str, StringConstraints(max_length=65_536)]
    timestamp: UtcDatetime


class LogBatchRequest(RequestModel):
    attempt: Annotated[Integer, Field(ge=1)]
    entries: Annotated[list[LogEntryIn], Field(min_length=1, max_length=500)]


class LogBatchResponse(ResponseModel):
    accepted: int
    duplicates: int
    dropped: int
    truncated: bool

    @classmethod
    def from_outcome(cls, outcome: LogIngestOutcome) -> Self:
        return cls.model_validate(outcome)


class LogEntryOut(ResponseModel):
    seq: int
    level: LogLevel
    stream: LogStream
    message: str
    timestamp: UtcDatetime


class LogPage(ResponseModel):
    task_id: UUID
    attempt: int
    entries: list[LogEntryOut]
    next_after_seq: int
    truncated: bool
    complete: bool

    @classmethod
    def from_data(cls, data: LogPageData) -> Self:
        return cls.model_validate(data)
