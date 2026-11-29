from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.config import get_settings
from todo_kalender.models import Space, TaskList, TaskListKind, User
from todo_kalender.utils import collection_path

INBOX_SLUG = "inbox"


def reserved_slugs() -> set[str]:
    """Collection slugs owned by the system inbox and the time log calendar."""
    return {INBOX_SLUG, get_settings().caldav_time_log_collection_slug}


async def _find_default_user(db: AsyncSession, username: str) -> User | None:
    result = await db.execute(select(User).where(User.username == username))
    return result.scalar_one_or_none()


async def get_or_create_default_user(db: AsyncSession) -> User:
    settings = get_settings()
    user = await _find_default_user(db, settings.default_username)
    if user:
        return user

    user = User(
        username=settings.default_username,
        display_name=settings.default_display_name,
        timezone=settings.default_timezone,
    )
    try:
        # Savepoint: a concurrent request may insert the same username first.
        async with db.begin_nested():
            db.add(user)
    except IntegrityError:
        user = await _find_default_user(db, settings.default_username)
        if not user:
            raise
    return user


async def _find_inbox(db: AsyncSession, user: User) -> TaskList | None:
    # The system inbox is the oldest kind=inbox list; a list that already owns the
    # reserved "inbox" slug is reused instead of colliding with it.
    for condition in (TaskList.kind == TaskListKind.inbox, TaskList.slug == INBOX_SLUG):
        result = await db.execute(
            select(TaskList)
            .where(TaskList.owner_user_id == user.id, condition)
            .order_by(TaskList.created_at)
            .limit(1)
        )
        inbox = result.scalars().first()
        if inbox:
            return inbox
    return None


async def get_or_create_inbox(db: AsyncSession) -> TaskList:
    user = await get_or_create_default_user(db)
    inbox = await _find_inbox(db, user)
    if inbox:
        return inbox

    inbox = TaskList(
        owner_user_id=user.id,
        slug=INBOX_SLUG,
        name="Inbox",
        kind=TaskListKind.inbox,
        caldav_collection_path=collection_path(user.username, INBOX_SLUG),
        sync_enabled=True,
    )
    try:
        async with db.begin_nested():
            db.add(inbox)
    except IntegrityError:
        inbox = await _find_inbox(db, user)
        if not inbox:
            raise
    return inbox


async def collection_path_in_use(db: AsyncSession, *paths: str) -> bool:
    """Spaces (VEVENT) and task lists (VTODO) share one CalDAV namespace."""
    if not paths:
        return False
    space_hit = await db.execute(
        select(Space.id).where(or_(*(Space.event_collection_path == p for p in paths))).limit(1)
    )
    if space_hit.first():
        return True
    list_hit = await db.execute(
        select(TaskList.id)
        .where(or_(*(TaskList.caldav_collection_path == p for p in paths)))
        .limit(1)
    )
    return list_hit.first() is not None
