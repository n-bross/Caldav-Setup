import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from todo_kalender.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class UTCDateTime(TypeDecorator):
    """Timezone-aware datetime that is always stored and returned as UTC.

    SQLite drops UTC offsets even with ``DateTime(timezone=True)``. Normalising to UTC
    on write (naive values are treated as UTC) and re-attaching UTC on read keeps the
    represented instant stable across SQLite and PostgreSQL.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class TaskStatus(StrEnum):
    open = "open"
    in_progress = "in_progress"
    blocked = "blocked"
    done = "done"
    cancelled = "cancelled"


class TaskListKind(StrEnum):
    space_default = "space_default"
    standalone = "standalone"
    inbox = "inbox"


class FocusBlockStatus(StrEnum):
    planned = "planned"
    active = "active"
    done = "done"
    skipped = "skipped"


class TimeEntrySource(StrEnum):
    timer = "timer"
    manual = "manual"
    ha = "ha"
    shortcut = "shortcut"
    clockify_import = "clockify_import"


class PromptChannel(StrEnum):
    home_assistant = "home_assistant"
    shortcut = "shortcut"
    mcp = "mcp"
    api = "api"


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(160))
    timezone: Mapped[str] = mapped_column(String(80), default="Europe/Berlin")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    spaces: Mapped[list["Space"]] = relationship(back_populates="owner")


class Space(Base):
    __tablename__ = "spaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    color: Mapped[str | None] = mapped_column(String(16), nullable=True)
    event_collection_path: Mapped[str] = mapped_column(String(255), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    owner: Mapped[User] = relationship(back_populates="spaces")
    task_lists: Mapped[list["TaskList"]] = relationship(back_populates="space")
    focus_blocks: Mapped[list["FocusBlock"]] = relationship(back_populates="space")


class TaskList(Base):
    __tablename__ = "task_lists"
    __table_args__ = (UniqueConstraint("slug", "owner_user_id", name="uq_task_lists_slug_owner"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    space_id: Mapped[str | None] = mapped_column(ForeignKey("spaces.id"), nullable=True, index=True)
    slug: Mapped[str] = mapped_column(String(80), index=True)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[TaskListKind] = mapped_column(
        Enum(TaskListKind, native_enum=False), default=TaskListKind.standalone
    )
    color: Mapped[str | None] = mapped_column(String(16), nullable=True)
    caldav_collection_path: Mapped[str] = mapped_column(String(255), unique=True)
    sync_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    owner: Mapped[User] = relationship()
    space: Mapped[Space | None] = relationship(back_populates="task_lists")
    tasks: Mapped[list["Task"]] = relationship(back_populates="task_list")


class Task(Base):
    __tablename__ = "tasks"
    # CalDAV only guarantees UID uniqueness within one collection (= one task list).
    __table_args__ = (
        Index("uq_tasks_list_caldav_uid", "list_id", "caldav_uid", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    list_id: Mapped[str] = mapped_column(ForeignKey("task_lists.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[TaskStatus] = mapped_column(
        Enum(TaskStatus, native_enum=False), default=TaskStatus.open, index=True
    )
    estimate_minutes: Mapped[int] = mapped_column(Integer, default=15)
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    defer_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    first_step: Mapped[str | None] = mapped_column(Text, nullable=True)
    energy_required: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rrule: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(40), default="manual")
    caldav_uid: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    caldav_href: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    task_list: Mapped[TaskList] = relationship(back_populates="tasks")
    focus_blocks: Mapped[list["FocusBlock"]] = relationship(back_populates="task")
    time_entries: Mapped[list["TimeEntry"]] = relationship(back_populates="task")


class FocusBlock(Base):
    __tablename__ = "focus_blocks"
    __table_args__ = (
        CheckConstraint("planned_end > planned_start", name="ck_focus_blocks_interval"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"), nullable=True, index=True)
    space_id: Mapped[str | None] = mapped_column(ForeignKey("spaces.id"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(255))
    planned_start: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    planned_end: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    status: Mapped[FocusBlockStatus] = mapped_column(
        Enum(FocusBlockStatus, native_enum=False), default=FocusBlockStatus.planned
    )
    caldav_uid: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    caldav_href: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    task: Mapped[Task | None] = relationship(back_populates="focus_blocks")
    space: Mapped[Space | None] = relationship(back_populates="focus_blocks")
    time_entries: Mapped[list["TimeEntry"]] = relationship(back_populates="focus_block")


class TimerSession(Base):
    __tablename__ = "timer_sessions"
    # At most one running timer: a unique partial index over a constant expression.
    __table_args__ = (
        Index(
            "uq_timer_sessions_single_running",
            text("(stopped_at IS NULL)"),
            unique=True,
            sqlite_where=text("stopped_at IS NULL"),
            postgresql_where=text("stopped_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"), nullable=True, index=True)
    focus_block_id: Mapped[str | None] = mapped_column(
        ForeignKey("focus_blocks.id"), nullable=True, index=True
    )
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    stopped_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class TimeEntry(Base):
    __tablename__ = "time_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"), nullable=True, index=True)
    focus_block_id: Mapped[str | None] = mapped_column(
        ForeignKey("focus_blocks.id"), nullable=True, index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    source: Mapped[TimeEntrySource] = mapped_column(
        Enum(TimeEntrySource, native_enum=False), default=TimeEntrySource.manual
    )
    energy_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    energy_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    task: Mapped[Task | None] = relationship(back_populates="time_entries")
    focus_block: Mapped[FocusBlock | None] = relationship(back_populates="time_entries")


class PromptEvent(Base):
    __tablename__ = "prompt_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    type: Mapped[str] = mapped_column(String(80), index=True)
    channel: Mapped[PromptChannel] = mapped_column(
        Enum(PromptChannel, native_enum=False), default=PromptChannel.home_assistant
    )
    scheduled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    ignored: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class DailyPlan(Base):
    __tablename__ = "daily_plans"
    __table_args__ = (
        UniqueConstraint("plan_date", "owner_user_id", name="uq_daily_plan_date_owner"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    plan_date: Mapped[str] = mapped_column(String(10), index=True)
    status: Mapped[str] = mapped_column(String(40), default="draft")
    plan_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(80), default="manual")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
