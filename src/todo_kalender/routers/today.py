from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.config import get_settings
from todo_kalender.database import get_db
from todo_kalender.models import FocusBlock, Task, TaskStatus, TimeEntry
from todo_kalender.schemas import FocusBlockResponse, TaskResponse, TodayResponse
from todo_kalender.services.timers import get_running_timer

router = APIRouter(prefix="/api", tags=["today"])


@router.get("/today", response_model=TodayResponse)
async def get_today(db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    tz = ZoneInfo(settings.default_timezone)
    today = datetime.now(tz).date()
    start = datetime.combine(today, time.min, tzinfo=tz).astimezone(UTC)
    # Exclusive upper bound: next local midnight (handles repeated hours at DST fall-back).
    end = datetime.combine(today + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)

    open_result = await db.execute(
        select(Task)
        .where(Task.status == TaskStatus.open)
        .order_by(Task.due_at.is_(None), Task.due_at, Task.created_at.desc())
        .limit(20)
    )
    in_progress_result = await db.execute(
        select(Task)
        .where(Task.status == TaskStatus.in_progress)
        .order_by(Task.updated_at.desc())
        .limit(20)
    )
    block_result = await db.execute(
        select(FocusBlock)
        .where(FocusBlock.planned_start >= start, FocusBlock.planned_start < end)
        .order_by(FocusBlock.planned_start)
    )
    minutes_result = await db.execute(
        select(func.coalesce(func.sum(TimeEntry.duration_minutes), 0)).where(
            TimeEntry.created_at >= start,
            TimeEntry.created_at < end,
        )
    )

    running_timer = await get_running_timer(db)

    return TodayResponse(
        date=today.isoformat(),
        open_tasks=[TaskResponse.model_validate(task) for task in open_result.scalars().all()],
        in_progress_tasks=[
            TaskResponse.model_validate(task) for task in in_progress_result.scalars().all()
        ],
        focus_blocks=[
            FocusBlockResponse.model_validate(block) for block in block_result.scalars().all()
        ],
        running_timer=running_timer,
        today_minutes=int(minutes_result.scalar_one() or 0),
    )

