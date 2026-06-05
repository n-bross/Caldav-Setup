import math
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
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
    result = await db.execute(select(TimerSession).where(TimerSession.stopped_at.is_(None)))
    return result.scalar_one_or_none()


async def start_timer(
    db: AsyncSession,
    *,
    task_id: str | None = None,
    focus_block_id: str | None = None,
) -> TimerSession:
    if not task_id and not focus_block_id:
        raise HTTPException(400, "task_id or focus_block_id is required")

    if focus_block_id and not task_id:
        focus_block = await db.get(FocusBlock, focus_block_id)
        if not focus_block:
            raise HTTPException(404, "Focus block not found")
        task_id = focus_block.task_id

    if task_id:
        task = await db.get(Task, task_id)
        if not task:
            raise HTTPException(404, "Task not found")
        task.status = TaskStatus.in_progress
        task.updated_at = datetime.now(UTC)

    running = await get_running_timer(db)
    if running:
        await stop_timer(db, note="Auto-stopped by new timer")

    if focus_block_id:
        focus_block = await db.get(FocusBlock, focus_block_id)
        if focus_block:
            focus_block.status = FocusBlockStatus.active
            focus_block.updated_at = datetime.now(UTC)

    timer = TimerSession(task_id=task_id, focus_block_id=focus_block_id)
    db.add(timer)
    await db.flush()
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
    timer.stopped_at = now
    timer.duration_minutes = duration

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

