from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.database import get_db
from todo_kalender.models import TimeEntry
from todo_kalender.schemas import TimeEntryCreate, TimeEntryResponse

router = APIRouter(prefix="/api/time-entries", tags=["time-entries"])


@router.post("", response_model=TimeEntryResponse, status_code=201)
async def create_time_entry(payload: TimeEntryCreate, db: AsyncSession = Depends(get_db)):
    entry = TimeEntry(**payload.model_dump())
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    return entry


@router.get("", response_model=list[TimeEntryResponse])
async def list_time_entries(
    task_id: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(TimeEntry)
    if task_id:
        stmt = stmt.where(TimeEntry.task_id == task_id)
    stmt = stmt.order_by(TimeEntry.created_at.desc()).limit(limit)
    result = await db.execute(stmt)
    return result.scalars().all()

