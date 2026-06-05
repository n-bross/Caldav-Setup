from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.database import get_db
from todo_kalender.models import Space, TaskList, TaskListKind
from todo_kalender.schemas import SpaceCreate, SpaceResponse
from todo_kalender.services.defaults import get_or_create_default_user
from todo_kalender.utils import collection_path, slugify

router = APIRouter(prefix="/api/spaces", tags=["spaces"])


@router.post("", response_model=SpaceResponse, status_code=201)
async def create_space(payload: SpaceCreate, db: AsyncSession = Depends(get_db)):
    user = await get_or_create_default_user(db)
    slug = slugify(payload.slug or payload.name)
    now = datetime.now(UTC)
    space = Space(
        owner_user_id=user.id,
        slug=slug,
        name=payload.name,
        color=payload.color,
        event_collection_path=collection_path(user.username, slug),
        created_at=now,
        updated_at=now,
    )
    db.add(space)
    await db.flush()

    if payload.create_default_task_list:
        task_list_slug = f"{slug}-tasks"
        db.add(
            TaskList(
                owner_user_id=user.id,
                space_id=space.id,
                slug=task_list_slug,
                name=f"{payload.name} Aufgaben",
                kind=TaskListKind.space_default,
                color=payload.color,
                caldav_collection_path=collection_path(user.username, task_list_slug),
                sync_enabled=True,
                created_at=now,
                updated_at=now,
            )
        )

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Space or collection path already exists") from exc

    await db.refresh(space)
    return space


@router.get("", response_model=list[SpaceResponse])
async def list_spaces(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Space).order_by(Space.name))
    return result.scalars().all()


@router.get("/{space_id}", response_model=SpaceResponse)
async def get_space(space_id: str, db: AsyncSession = Depends(get_db)):
    space = await db.get(Space, space_id)
    if not space:
        raise HTTPException(404, "Space not found")
    return space

