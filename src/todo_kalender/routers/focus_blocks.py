from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.database import get_db
from todo_kalender.models import FocusBlock, Space, Task, TaskList
from todo_kalender.schemas import FocusBlockCreate, FocusBlockResponse, FocusBlockUpdate

router = APIRouter(prefix="/api/focus-blocks", tags=["focus-blocks"])


@router.post("", response_model=FocusBlockResponse, status_code=201)
async def create_focus_block(payload: FocusBlockCreate, db: AsyncSession = Depends(get_db)):
    task = await db.get(Task, payload.task_id) if payload.task_id else None
    if payload.task_id and not task:
        raise HTTPException(404, "Task not found")

    space_id = payload.space_id
    if space_id is not None and not await db.get(Space, space_id):
        raise HTTPException(404, "Space not found")
    if task and not space_id:
        task_list = await db.get(TaskList, task.list_id)
        space_id = task_list.space_id if task_list else None

    title = payload.title or (task.title if task else "Fokusblock")
    now = datetime.now(UTC)
    block = FocusBlock(
        task_id=payload.task_id,
        space_id=space_id,
        title=title,
        planned_start=payload.planned_start,
        planned_end=payload.planned_end,
        created_at=now,
        updated_at=now,
    )
    db.add(block)
    await commit_or_conflict(db)
    await db.refresh(block)
    return block


async def commit_or_conflict(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError as exc:
        # e.g. the planned_end > planned_start check after a concurrent partial update
        await db.rollback()
        raise HTTPException(409, "Focus block update conflicts with the stored state") from exc


@router.get("", response_model=list[FocusBlockResponse])
async def list_focus_blocks(
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(FocusBlock).order_by(FocusBlock.planned_start).limit(limit)
    )
    return result.scalars().all()


@router.patch("/{focus_block_id}", response_model=FocusBlockResponse)
async def update_focus_block(
    focus_block_id: str,
    payload: FocusBlockUpdate,
    db: AsyncSession = Depends(get_db),
):
    block = await db.get(FocusBlock, focus_block_id)
    if not block:
        raise HTTPException(404, "Focus block not found")

    updates = payload.model_dump(exclude_unset=True)
    planned_start = updates.get("planned_start", block.planned_start)
    planned_end = updates.get("planned_end", block.planned_end)
    if planned_end <= planned_start:
        raise HTTPException(400, "planned_end must be after planned_start")

    for field, value in updates.items():
        setattr(block, field, value)
    block.updated_at = datetime.now(UTC)
    await commit_or_conflict(db)
    await db.refresh(block)
    return block

