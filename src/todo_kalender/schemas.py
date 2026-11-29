from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from todo_kalender.models import FocusBlockStatus, TaskListKind, TaskStatus, TimeEntrySource


def _to_utc(value: datetime) -> datetime:
    # Policy: timestamps without an offset are interpreted as UTC.
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


UTCDatetime = Annotated[datetime, AfterValidator(_to_utc)]
# Supplied references must be real IDs; an empty string would skip existence checks.
RefId = Annotated[str, Field(min_length=1, max_length=36)]
# Home Assistant templates send "" for "no ID"; treat that as omitted.
LenientRefId = Annotated[RefId | None, BeforeValidator(lambda v: v or None)]


def _reject_explicit_nulls(model: BaseModel, fields: tuple[str, ...]) -> None:
    for field in fields:
        if field in model.model_fields_set and getattr(model, field) is None:
            raise ValueError(f"{field} cannot be null")


class OrmModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SpaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    slug: str | None = Field(default=None, max_length=80)
    color: str | None = Field(default=None, max_length=16)
    create_default_task_list: bool = True


class SpaceResponse(OrmModel):
    id: str
    slug: str
    name: str
    color: str | None
    event_collection_path: str
    active: bool
    created_at: datetime
    updated_at: datetime


class TaskListCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    slug: str | None = Field(default=None, max_length=80)
    space_id: RefId | None = None
    kind: TaskListKind = TaskListKind.standalone
    color: str | None = Field(default=None, max_length=16)
    sync_enabled: bool = True


class TaskListResponse(OrmModel):
    id: str
    space_id: str | None
    slug: str
    name: str
    kind: TaskListKind
    color: str | None
    caldav_collection_path: str
    sync_enabled: bool
    created_at: datetime
    updated_at: datetime


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    list_id: RefId | None = None
    notes: str | None = None
    estimate_minutes: int = Field(default=15, ge=1, le=24 * 60)
    due_at: UTCDatetime | None = None
    defer_until: UTCDatetime | None = None
    priority: int = Field(default=0, ge=0, le=9)
    first_step: str | None = None
    energy_required: int | None = Field(default=None, ge=1, le=5)
    rrule: str | None = None
    source: str = "manual"


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    list_id: RefId | None = None
    notes: str | None = None
    status: TaskStatus | None = None
    estimate_minutes: int | None = Field(default=None, ge=1, le=24 * 60)
    due_at: UTCDatetime | None = None
    defer_until: UTCDatetime | None = None
    priority: int | None = Field(default=None, ge=0, le=9)
    first_step: str | None = None
    energy_required: int | None = Field(default=None, ge=1, le=5)
    rrule: str | None = None

    @model_validator(mode="after")
    def no_null_for_required_columns(self):
        _reject_explicit_nulls(
            self, ("title", "list_id", "status", "estimate_minutes", "priority")
        )
        return self


class TaskResponse(OrmModel):
    id: str
    list_id: str
    title: str
    notes: str | None
    status: TaskStatus
    estimate_minutes: int
    due_at: datetime | None
    defer_until: datetime | None
    priority: int
    first_step: str | None
    energy_required: int | None
    rrule: str | None
    source: str
    caldav_uid: str | None
    created_at: datetime
    updated_at: datetime


class FocusBlockCreate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    task_id: RefId | None = None
    space_id: RefId | None = None
    planned_start: UTCDatetime
    planned_end: UTCDatetime

    @model_validator(mode="after")
    def end_after_start(self):
        if self.planned_end <= self.planned_start:
            raise ValueError("planned_end must be after planned_start")
        return self


class FocusBlockUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    planned_start: UTCDatetime | None = None
    planned_end: UTCDatetime | None = None
    status: FocusBlockStatus | None = None

    @model_validator(mode="after")
    def no_null_for_required_columns(self):
        _reject_explicit_nulls(self, ("title", "planned_start", "planned_end", "status"))
        return self


class FocusBlockResponse(OrmModel):
    id: str
    task_id: str | None
    space_id: str | None
    title: str
    planned_start: datetime
    planned_end: datetime
    status: FocusBlockStatus
    caldav_uid: str | None
    created_at: datetime
    updated_at: datetime


class TimerStart(BaseModel):
    task_id: RefId | None = None
    focus_block_id: RefId | None = None


class TimerStop(BaseModel):
    note: str | None = None
    energy_after: int | None = Field(default=None, ge=1, le=5)


class TimerResponse(OrmModel):
    id: str
    task_id: str | None
    focus_block_id: str | None
    started_at: datetime
    stopped_at: datetime | None
    duration_minutes: int | None


class TimeEntryCreate(BaseModel):
    task_id: RefId | None = None
    focus_block_id: RefId | None = None
    started_at: UTCDatetime | None = None
    ended_at: UTCDatetime | None = None
    duration_minutes: int = Field(ge=1, le=24 * 60)
    source: TimeEntrySource = TimeEntrySource.manual
    energy_before: int | None = Field(default=None, ge=1, le=5)
    energy_after: int | None = Field(default=None, ge=1, le=5)
    note: str | None = None

    @model_validator(mode="after")
    def ended_after_started(self):
        if self.started_at and self.ended_at and self.ended_at < self.started_at:
            raise ValueError("ended_at must not be before started_at")
        return self


class TimeEntryResponse(OrmModel):
    id: str
    task_id: str | None
    focus_block_id: str | None
    started_at: datetime | None
    ended_at: datetime | None
    duration_minutes: int
    source: TimeEntrySource
    energy_before: int | None
    energy_after: int | None
    note: str | None
    created_at: datetime


class HomeAssistantWebhook(BaseModel):
    action: str
    task_id: LenientRefId = None
    focus_block_id: LenientRefId = None
    text: str | None = None
    snooze_minutes: int | None = Field(default=None, ge=1, le=240)
    duration_minutes: int | None = Field(default=None, ge=1, le=24 * 60)
    energy_before: int | None = Field(default=None, ge=1, le=5)
    energy_after: int | None = Field(default=None, ge=1, le=5)
    payload: dict | None = None


class TodayResponse(BaseModel):
    date: str
    open_tasks: list[TaskResponse]
    in_progress_tasks: list[TaskResponse]
    focus_blocks: list[FocusBlockResponse]
    running_timer: TimerResponse | None
    today_minutes: int
