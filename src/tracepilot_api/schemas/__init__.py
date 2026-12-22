import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, field_validator

ID32 = re.compile(r"^[0-9a-f]{32}$")
ID16 = re.compile(r"^[0-9a-f]{16}$")
LABEL = r"^[A-Za-z0-9_.:/-]{1,128}$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SpanIn(StrictModel):
    span_id: str = Field(pattern=ID16.pattern)
    parent_span_id: str | None = Field(default=None, pattern=ID16.pattern)
    name: str = Field(pattern=LABEL)
    kind: Literal["internal", "tool", "retrieval", "llm"]
    started_at: AwareDatetime
    ended_at: AwareDatetime
    status: Literal["ok", "error"]
    model: str | None = Field(default=None, pattern=LABEL)
    input_tokens: StrictInt | None = Field(default=None, ge=0, le=10_000_000)
    output_tokens: StrictInt | None = Field(default=None, ge=0, le=10_000_000)
    error_type: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$")
    provider: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")
    prompt_version: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:@/-]{1,128}$")
    cached_input_tokens: StrictInt | None = Field(default=None, ge=0, le=10_000_000)

    @field_validator("span_id", "parent_span_id")
    @classmethod
    def nonzero_span_id(cls, value):
        if value is not None and set(value) == {"0"}:
            raise ValueError("Identifier must not be zero.")
        return value

    @field_validator("started_at", "ended_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class TraceIn(StrictModel):
    trace_id: str = Field(pattern=ID32.pattern)
    environment: str = Field(default="development", pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    session_id: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9_.:-]{1,128}$",
        description="Opaque identifier only; callers must never use emails or names.",
    )
    service: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:/-]{1,64}$")
    spans: list[SpanIn] = Field(min_length=1, max_length=100)

    @field_validator("trace_id")
    @classmethod
    def nonzero_trace_id(cls, value):
        if set(value) == {"0"}:
            raise ValueError("Identifier must not be zero.")
        return value


class IngestResult(BaseModel):
    trace_id: str
    created: bool


class TraceSummary(BaseModel):
    trace_id: str
    name: str
    environment: str
    status: str
    started_at: datetime
    ended_at: datetime
    duration_ms: float
    span_count: int
    session_id: str | None = None
    total_tokens: int | None = None
    service: str | None = None
    incomplete: bool = False
    incomplete_reason: str | None = None


class TraceList(BaseModel):
    items: list[TraceSummary]
    next_cursor: str | None = None


class SpanOut(BaseModel):
    span_id: str
    parent_span_id: str | None
    name: str
    kind: str
    status: str
    started_at: datetime
    ended_at: datetime
    duration_ms: float
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    error_type: str | None
    provider: str | None = None
    prompt_version: str | None = None
    cached_input_tokens: int | None = None


class TraceDetail(TraceSummary):
    spans: list[SpanOut]
    snapshot: dict | None = None


class SessionSummary(BaseModel):
    session_id: str
    trace_count: int
    error_count: int
    first_started_at: datetime
    last_ended_at: datetime
    duration_ms: float
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    environments: list[str]


class SessionDetail(SessionSummary):
    traces: list[TraceSummary]


class SessionList(BaseModel):
    items: list[SessionSummary]
    next_cursor: str | None = None


class ProjectOut(BaseModel):
    id: str
    name: str
    is_demo: bool
    created_at: datetime
    environments: list[str]
