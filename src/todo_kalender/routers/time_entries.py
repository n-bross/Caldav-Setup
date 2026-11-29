from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.database import get_db
from todo_kalender.models import FocusBlock, Task, TimeEntry
from todo_kalender.schemas import TimeEntryCreate, TimeEntryResponse

router = APIRouter(prefix="/api/time-entries", tags=["time-entries"])


@router.post("", response_model=TimeEntryResponse, status_code=201)
async def create_time_entry(payload: TimeEntryCreate, db: AsyncSession = Depends(get_db)):
    await ensure_references_exist(db, payload.task_id, payload.focus_block_id)
    entry = TimeEntry(**payload.model_dump())
    db.add(entry)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Referenced task or focus block no longer exists") from exc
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



async def ensure_references_exist(
    db: AsyncSession, task_id: str | None, focus_block_id: str | None
) -> None:
    if task_id is not None and not await db.get(Task, task_id):
        raise HTTPException(404, "Task not found")
    if focus_block_id is not None and not await db.get(FocusBlock, focus_block_id):
        raise HTTPException(404, "Focus block not found")
