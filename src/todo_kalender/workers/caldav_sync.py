from __future__ import annotations

import asyncio
import logging

from todo_kalender.config import get_settings
from todo_kalender.database import async_session, init_db
from todo_kalender.services.caldav import sync_caldav

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("todo_kalender.caldav_sync")


async def run_once() -> dict:
    settings = get_settings()
    async with async_session() as db:
        return await sync_caldav(
            db,
            pull=settings.caldav_sync_pull,
            push=settings.caldav_sync_push,
        )


async def run_forever() -> None:
    settings = get_settings()
    await init_db()
    logger.info(
        "Starting CalDAV sync worker interval=%ss pull=%s push=%s",
        settings.caldav_sync_interval_seconds,
        settings.caldav_sync_pull,
        settings.caldav_sync_push,
    )

    while True:
        try:
            result = await run_once()
            # Only counters: raw error strings can contain collection paths or object URLs.
            summary = {key: value for key, value in result.items() if key != "errors"}
            error_count = len(result.get("errors") or [])
            if error_count:
                logger.warning(
                    "CalDAV sync completed with %d error(s): %s", error_count, summary
                )
            else:
                logger.info("CalDAV sync completed: %s", summary)
        except Exception:
            logger.exception("CalDAV sync failed")

        await asyncio.sleep(settings.caldav_sync_interval_seconds)


def main() -> None:
    try:
        asyncio.run(run_forever())
    except KeyboardInterrupt:
        logger.info("CalDAV sync worker stopped")


if __name__ == "__main__":
    main()
