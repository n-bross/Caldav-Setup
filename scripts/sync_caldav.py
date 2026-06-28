#!/usr/bin/env python3
import asyncio
import json

from todo_kalender.database import async_session, init_db
from todo_kalender.services.caldav import sync_caldav


async def main() -> None:
    await init_db()
    async with async_session() as db:
        result = await sync_caldav(db)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())

