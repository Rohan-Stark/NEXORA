from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictBool,
    StrictInt,
)


def _format_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _numbers_only(value: Any) -> Any:
    if isinstance(value, bool | str):
        raise ValueError("must be a number")
    return value


# Contract: timestamps are ISO 8601 UTC with millisecond precision and a trailing Z.
UtcDatetime = Annotated[
    AwareDatetime, PlainSerializer(_format_utc, return_type=str, when_used="json")
]
Integer = StrictInt
Flag = StrictBool
Number = Annotated[float, BeforeValidator(_numbers_only), Field(allow_inf_nan=False)]


class RequestModel(BaseModel):
    """Requests reject unknown fields (contract: strict request validation)."""

    model_config = ConfigDict(extra="forbid")


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ErrorDetail(ResponseModel):
    field: str | None = None
    problem: str | None = None
    current_status: str | None = None
    violations: list[str] | None = None


class ErrorContent(ResponseModel):
    code: str
    message: str
    details: list[ErrorDetail] | None = None
    correlation_id: str | None = None


class ErrorResponse(ResponseModel):
    error: ErrorContent


class Page[T](ResponseModel):
    items: list[T]
    next_cursor: str | None
