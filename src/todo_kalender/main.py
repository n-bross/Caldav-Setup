from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from todo_kalender.config import get_settings
from todo_kalender.database import init_db
from todo_kalender.routers import (
    focus_blocks,
    home_assistant,
    spaces,
    sync,
    task_lists,
    tasks,
    time_entries,
    timer,
    today,
)
from todo_kalender.security import ApiTokenMiddleware


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if get_settings().init_db_on_startup:
        await init_db()
    yield


settings = get_settings()

app = FastAPI(
    title="Todo-Kalender",
    description="ADHD-friendly calendar, task, time tracking and prompt orchestration.",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.public_docs_enabled else None,
    redoc_url="/redoc" if settings.public_docs_enabled else None,
    openapi_url="/openapi.json" if settings.public_docs_enabled else None,
)

# Starlette runs the last-added middleware first: CORS must wrap the token check so
# browser preflights (which never carry the token) are answered before authentication.
app.add_middleware(ApiTokenMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(spaces.router)
app.include_router(task_lists.router)
app.include_router(tasks.router)
app.include_router(focus_blocks.router)
app.include_router(timer.router)
app.include_router(time_entries.router)
app.include_router(today.router)
app.include_router(home_assistant.router)
app.include_router(sync.router)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "todo-kalender"}


@app.get("/")
async def root():
    if not get_settings().public_docs_enabled:
        raise HTTPException(404, "Not found")
    return {
        "service": "Todo-Kalender",
        "docs": "/docs",
        "core": [
            "GET/POST /api/spaces",
            "GET/POST /api/task-lists",
            "GET/POST /api/tasks",
            "GET/POST /api/focus-blocks",
            "POST /api/timer/start",
            "POST /api/timer/stop",
            "GET /api/today",
            "POST /api/ha/webhook/{event_type}",
            "POST /api/sync/caldav",
        ],
    }
