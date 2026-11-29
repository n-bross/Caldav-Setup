from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.database import get_db
from todo_kalender.models import Space, TaskList, TaskListKind
from todo_kalender.schemas import SpaceCreate, SpaceResponse
from todo_kalender.services.defaults import (
    collection_path_in_use,
    get_or_create_default_user,
    reserved_slugs,
)
from todo_kalender.utils import collection_path, slugify

router = APIRouter(prefix="/api/spaces", tags=["spaces"])

SLUG_MAX = 80  # Space.slug / TaskList.slug
LIST_NAME_MAX = 160  # TaskList.name
LIST_NAME_SUFFIX = " Aufgaben"


@router.post("", response_model=SpaceResponse, status_code=201)
async def create_space(payload: SpaceCreate, db: AsyncSession = Depends(get_db)):
    user = await get_or_create_default_user(db)
    suffix = "-tasks" if payload.create_default_task_list else ""
    max_slug = SLUG_MAX - len(suffix)
    slug = slugify(payload.slug or payload.name)
    if len(slug) > max_slug:
        if payload.slug:
            raise HTTPException(422, f"slug must be at most {max_slug} characters")
        slug = slug[:max_slug].rstrip("-") or "item"
    task_list_slug = f"{slug}{suffix}"
    task_list_name = f"{payload.name[: LIST_NAME_MAX - len(LIST_NAME_SUFFIX)]}{LIST_NAME_SUFFIX}"

    space_path = collection_path(user.username, slug)
    paths = [space_path]
    if payload.create_default_task_list:
        paths.append(collection_path(user.username, task_list_slug))
    if {slug, task_list_slug} & reserved_slugs() or await collection_path_in_use(db, *paths):
        raise HTTPException(409, "Space or collection path already exists")

    now = datetime.now(UTC)
    space = Space(
        owner_user_id=user.id,
        slug=slug,
        name=payload.name,
        color=payload.color,
        event_collection_path=space_path,
        created_at=now,
        updated_at=now,
    )
    db.add(space)

    if payload.create_default_task_list:
        db.add(
            TaskList(
                owner_user_id=user.id,
                space=space,
                slug=task_list_slug,
                name=task_list_name,
                kind=TaskListKind.space_default,
                color=payload.color,
                caldav_collection_path=collection_path(user.username, task_list_slug),
                sync_enabled=True,
                created_at=now,
                updated_at=now,
            )
        )

    try:
        await db.flush()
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

