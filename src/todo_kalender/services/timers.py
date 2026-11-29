import math
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.models import (
    FocusBlock,
    FocusBlockStatus,
    Task,
    TaskStatus,
    TimeEntry,
    TimeEntrySource,
    TimerSession,
)


def _aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


async def get_running_timer(db: AsyncSession) -> TimerSession | None:
    # The database allows at most one running timer; `first()` keeps legacy databases
    # with duplicates recoverable instead of raising MultipleResultsFound.
    result = await db.execute(
        select(TimerSession)
        .where(TimerSession.stopped_at.is_(None))
        .order_by(TimerSession.started_at.desc())
    )
    return result.scalars().first()


async def start_timer(
    db: AsyncSession,
    *,
    task_id: str | None = None,
    focus_block_id: str | None = None,
) -> TimerSession:
    if task_id is None and focus_block_id is None:
        raise HTTPException(400, "task_id or focus_block_id is required")
    if task_id == "" or focus_block_id == "":
        raise HTTPException(400, "IDs must not be empty")

    # Validate every reference before touching the running timer.
    focus_block = None
    if focus_block_id is not None:
        focus_block = await db.get(FocusBlock, focus_block_id)
        if not focus_block:
            raise HTTPException(404, "Focus block not found")
        if focus_block.task_id:
            if task_id is None:
                task_id = focus_block.task_id
            elif task_id != focus_block.task_id:
                raise HTTPException(409, "task_id does not match the focus block's task")

    task = None
    if task_id is not None:
        task = await db.get(Task, task_id)
        if not task:
            raise HTTPException(404, "Task not found")

    running = await get_running_timer(db)
    if running:
        await stop_timer(db, note="Auto-stopped by new timer")

    now = datetime.now(UTC)
    if task:
        task.status = TaskStatus.in_progress
        task.updated_at = now
    if focus_block:
        focus_block.status = FocusBlockStatus.active
        focus_block.updated_at = now

    timer = TimerSession(task_id=task_id, focus_block_id=focus_block_id)
    try:
        # The unique "single running timer" index rejects a concurrent start.
        async with db.begin_nested():
            db.add(timer)
    except IntegrityError as exc:
        raise HTTPException(409, "Another timer was started concurrently; retry") from exc
    return timer


async def stop_timer(
    db: AsyncSession,
    *,
    note: str | None = None,
    energy_after: int | None = None,
) -> TimerSession:
    timer = await get_running_timer(db)
    if not timer:
        raise HTTPException(404, "No running timer")

    now = datetime.now(UTC)
    started_at = _aware(timer.started_at)
    duration = max(1, math.ceil((now - started_at).total_seconds() / 60))

    # Claim the timer atomically so concurrent stops cannot both record an entry.
    claimed = await db.execute(
        update(TimerSession)
        .where(TimerSession.id == timer.id, TimerSession.stopped_at.is_(None))
        .values(stopped_at=now, duration_minutes=duration)
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        raise HTTPException(409, "Timer was stopped concurrently")
    await db.refresh(timer)

    entry = TimeEntry(
        task_id=timer.task_id,
        focus_block_id=timer.focus_block_id,
        started_at=timer.started_at,
        ended_at=now,
        duration_minutes=duration,
        source=TimeEntrySource.timer,
        energy_after=energy_after,
        note=note,
    )
    db.add(entry)

    if timer.focus_block_id:
        focus_block = await db.get(FocusBlock, timer.focus_block_id)
        if focus_block:
            focus_block.status = FocusBlockStatus.done
            focus_block.updated_at = now

    await db.flush()
    return timer
