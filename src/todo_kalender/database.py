import logging
from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from todo_kalender.config import get_settings


class Base(DeclarativeBase):
    pass


def create_engine_and_session():
    settings = get_settings()
    if ":memory:" in settings.database_url or settings.database_url.rstrip("/").endswith(
        "sqlite+aiosqlite:"
    ):
        # A shared in-memory connection mixes the transactions of concurrent requests.
        raise ValueError("In-memory SQLite is not supported; use a file-backed database URL.")

    engine = create_async_engine(settings.database_url, echo=False)
    session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    return engine, session


engine, async_session = create_engine_and_session()


async def reset_database_connection() -> None:
    global async_session, engine

    await engine.dispose()
    engine, async_session = create_engine_and_session()


logger = logging.getLogger("todo_kalender.database")


async def init_db() -> None:
    from todo_kalender import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await upgrade_schema()


async def upgrade_schema() -> None:
    """Best-effort, idempotent upgrades for databases created by older versions.

    ``create_all`` only creates missing tables, so indexes and constraints added later are
    applied here. Each step runs in its own transaction and only logs on failure (for
    example when existing rows violate a new constraint) so startup is never blocked.
    """
    steps: list[tuple[str, str]] = [
        (
            "uq_timer_sessions_single_running",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_timer_sessions_single_running "
            "ON timer_sessions ((stopped_at IS NULL)) WHERE stopped_at IS NULL",
        ),
        (
            "uq_tasks_list_caldav_uid",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_list_caldav_uid "
            "ON tasks (list_id, caldav_uid)",
        ),
    ]
    if engine.dialect.name == "postgresql":
        steps += [
            (
                "drop global tasks.caldav_uid uniqueness",
                "ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_caldav_uid_key",
            ),
            (
                "ck_focus_blocks_interval",
                "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint "
                "WHERE conname = 'ck_focus_blocks_interval') THEN "
                "ALTER TABLE focus_blocks ADD CONSTRAINT "
                "ck_focus_blocks_interval CHECK (planned_end > planned_start); "
                "END IF; END $$",
            ),
        ]

    for name, step in steps:
        try:
            async with engine.begin() as conn:
                await conn.execute(text(step))
        except Exception:  # noqa: BLE001
            logger.warning("Schema upgrade step %r failed", name, exc_info=True)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with async_session() as session:
        yield session
