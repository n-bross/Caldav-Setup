from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.database import get_db
from todo_kalender.models import Task, TaskList, TaskStatus
from todo_kalender.schemas import TaskCreate, TaskResponse, TaskUpdate
from todo_kalender.services.defaults import get_or_create_inbox

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.post("", response_model=TaskResponse, status_code=201)
async def create_task(payload: TaskCreate, db: AsyncSession = Depends(get_db)):
    task_list = await db.get(TaskList, payload.list_id) if payload.list_id else None
    if payload.list_id and not task_list:
        raise HTTPException(404, "Task list not found")
    if not task_list:
        task_list = await get_or_create_inbox(db)

    now = datetime.now(UTC)
    task = Task(
        list_id=task_list.id,
        title=payload.title,
        notes=payload.notes,
        estimate_minutes=payload.estimate_minutes,
        due_at=payload.due_at,
        defer_until=payload.defer_until,
        priority=payload.priority,
        first_step=payload.first_step,
        energy_required=payload.energy_required,
        rrule=payload.rrule,
        source=payload.source,
        created_at=now,
        updated_at=now,
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


@router.get("", response_model=list[TaskResponse])
async def list_tasks(
    status: TaskStatus | None = None,
    list_id: str | None = None,
    space_id: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Task)
    if status:
        stmt = stmt.where(Task.status == status)
    if list_id:
        stmt = stmt.where(Task.list_id == list_id)
    if space_id:
        stmt = stmt.join(TaskList).where(TaskList.space_id == space_id)
    stmt = stmt.order_by(Task.due_at.is_(None), Task.due_at, Task.created_at.desc()).limit(limit)
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/{task_id}", response_model=TaskResponse)
async def get_task(task_id: str, db: AsyncSession = Depends(get_db)):
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    return task


@router.patch("/{task_id}", response_model=TaskResponse)
async def update_task(task_id: str, payload: TaskUpdate, db: AsyncSession = Depends(get_db)):
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Task not found")

    updates = payload.model_dump(exclude_unset=True)
    if (
        "list_id" in updates
        and updates["list_id"]
        and not await db.get(TaskList, updates["list_id"])
    ):
        raise HTTPException(404, "Task list not found")

    for field, value in updates.items():
        setattr(task, field, value)
    task.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(task)
    return task


@router.post("/{task_id}/complete", response_model=TaskResponse)
async def complete_task(task_id: str, db: AsyncSession = Depends(get_db)):
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    task.status = TaskStatus.done
    task.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(task)
    return task
