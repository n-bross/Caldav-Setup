from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.config import get_settings
from todo_kalender.database import get_db
from todo_kalender.services.caldav import sync_caldav
from todo_kalender.utils import collection_path

router = APIRouter(prefix="/api/sync", tags=["sync"])


@router.post("/caldav")
async def sync_caldav_endpoint(
    dry_run: bool = Query(default=False),
    pull: bool = Query(default=True),
    push: bool = Query(default=True),
    db: AsyncSession = Depends(get_db),
):
    return await sync_caldav(db, dry_run=dry_run, pull=pull, push=push)


@router.get("/caldav/status")
async def caldav_status():
    settings = get_settings()
    return {
        "caldav_url": settings.caldav_url,
        "caldav_user": settings.caldav_user,
        # Same path the sync writes to (owned by the default application user).
        "time_log_collection": collection_path(
            settings.default_username, settings.caldav_time_log_collection_slug
        ),
    }
