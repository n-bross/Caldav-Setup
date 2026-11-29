from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.database import get_db
from todo_kalender.models import Space, TaskList, TaskListKind
from todo_kalender.schemas import TaskListCreate, TaskListResponse
from todo_kalender.services.defaults import (
    collection_path_in_use,
    get_or_create_default_user,
    reserved_slugs,
)
from todo_kalender.utils import collection_path, slugify

router = APIRouter(prefix="/api/task-lists", tags=["task-lists"])


@router.post("", response_model=TaskListResponse, status_code=201)
async def create_task_list(payload: TaskListCreate, db: AsyncSession = Depends(get_db)):
    user = await get_or_create_default_user(db)
    if payload.kind == TaskListKind.inbox:
        raise HTTPException(422, "The inbox is created automatically")
    if payload.space_id is not None and not await db.get(Space, payload.space_id):
        raise HTTPException(404, "Space not found")

    slug = slugify(payload.slug or payload.name)[:80].rstrip("-") or "item"  # TaskList.slug
    path = collection_path(user.username, slug)
    if slug in reserved_slugs() or await collection_path_in_use(db, path):
        raise HTTPException(409, "Task list or collection path already exists")
    now = datetime.now(UTC)
    task_list = TaskList(
        owner_user_id=user.id,
        space_id=payload.space_id,
        slug=slug,
        name=payload.name,
        kind=payload.kind,
        color=payload.color,
        caldav_collection_path=path,
        sync_enabled=payload.sync_enabled,
        created_at=now,
        updated_at=now,
    )
    db.add(task_list)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Task list or collection path already exists") from exc

    await db.refresh(task_list)
    return task_list


@router.get("", response_model=list[TaskListResponse])
async def list_task_lists(
    space_id: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(TaskList).order_by(TaskList.kind, TaskList.name)
    if space_id:
        stmt = stmt.where(TaskList.space_id == space_id)
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/{task_list_id}", response_model=TaskListResponse)
async def get_task_list(task_list_id: str, db: AsyncSession = Depends(get_db)):
    task_list = await db.get(TaskList, task_list_id)
    if not task_list:
        raise HTTPException(404, "Task list not found")
    return task_list

