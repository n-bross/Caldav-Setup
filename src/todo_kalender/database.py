from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import StaticPool

from todo_kalender.config import get_settings


class Base(DeclarativeBase):
    pass


def create_engine_and_session():
    settings = get_settings()
    engine_kwargs = {"echo": False}
    if settings.database_url == "sqlite+aiosqlite:///:memory:":
        engine_kwargs["poolclass"] = StaticPool
        engine_kwargs["connect_args"] = {"check_same_thread": False}

    engine = create_async_engine(settings.database_url, **engine_kwargs)
    session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    return engine, session


engine, async_session = create_engine_and_session()


async def reset_database_connection() -> None:
    global async_session, engine

    await engine.dispose()
    engine, async_session = create_engine_and_session()


async def init_db() -> None:
    from todo_kalender import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with async_session() as session:
        yield session
