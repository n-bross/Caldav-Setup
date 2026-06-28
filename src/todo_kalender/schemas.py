from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from todo_kalender.models import FocusBlockStatus, TaskListKind, TaskStatus, TimeEntrySource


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
    space_id: str | None = None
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
    list_id: str | None = None
    notes: str | None = None
    estimate_minutes: int = Field(default=15, ge=1, le=24 * 60)
    due_at: datetime | None = None
    defer_until: datetime | None = None
    priority: int = Field(default=0, ge=0, le=9)
    first_step: str | None = None
    energy_required: int | None = Field(default=None, ge=1, le=5)
    rrule: str | None = None
    source: str = "manual"


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    list_id: str | None = None
    notes: str | None = None
    status: TaskStatus | None = None
    estimate_minutes: int | None = Field(default=None, ge=1, le=24 * 60)
    due_at: datetime | None = None
    defer_until: datetime | None = None
    priority: int | None = Field(default=None, ge=0, le=9)
    first_step: str | None = None
    energy_required: int | None = Field(default=None, ge=1, le=5)
    rrule: str | None = None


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
    task_id: str | None = None
    space_id: str | None = None
    planned_start: datetime
    planned_end: datetime

    @field_validator("planned_end")
    @classmethod
    def end_after_start(cls, value: datetime, info):
        planned_start = info.data.get("planned_start")
        if planned_start and value <= planned_start:
            raise ValueError("planned_end must be after planned_start")
        return value


class FocusBlockUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    status: FocusBlockStatus | None = None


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
    task_id: str | None = None
    focus_block_id: str | None = None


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
    task_id: str | None = None
    focus_block_id: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_minutes: int = Field(ge=1, le=24 * 60)
    source: TimeEntrySource = TimeEntrySource.manual
    energy_before: int | None = Field(default=None, ge=1, le=5)
    energy_after: int | None = Field(default=None, ge=1, le=5)
    note: str | None = None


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
    task_id: str | None = None
    focus_block_id: str | None = None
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
