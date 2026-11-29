#!/usr/bin/env python3
import asyncio
import json
import sys

from todo_kalender.database import async_session, init_db
from todo_kalender.services.caldav import sync_caldav


async def main() -> int:
    await init_db()
    async with async_session() as db:
        result = await sync_caldav(db)
    print(json.dumps(result, indent=2))
    # Partial failures are collected in "errors" instead of raised: signal them to callers.
    return 1 if result.get("errors") else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

