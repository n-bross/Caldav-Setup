from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.config import get_settings
from todo_kalender.models import TaskList, TaskListKind, User
from todo_kalender.utils import collection_path


async def get_or_create_default_user(db: AsyncSession) -> User:
    settings = get_settings()
    result = await db.execute(select(User).where(User.username == settings.default_username))
    user = result.scalar_one_or_none()
    if user:
        return user

    user = User(
        username=settings.default_username,
        display_name=settings.default_display_name,
        timezone=settings.default_timezone,
    )
    db.add(user)
    await db.flush()
    return user


async def get_or_create_inbox(db: AsyncSession) -> TaskList:
    user = await get_or_create_default_user(db)
    result = await db.execute(
        select(TaskList).where(
            TaskList.owner_user_id == user.id,
            TaskList.kind == TaskListKind.inbox,
        )
    )
    inbox = result.scalar_one_or_none()
    if inbox:
        return inbox

    inbox = TaskList(
        owner_user_id=user.id,
        slug="inbox",
        name="Inbox",
        kind=TaskListKind.inbox,
        caldav_collection_path=collection_path(user.username, "inbox"),
        sync_enabled=True,
    )
    db.add(inbox)
    await db.flush()
    return inbox

