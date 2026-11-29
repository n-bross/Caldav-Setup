import asyncio

from sqlalchemy import select

from todo_kalender.models import Task, TaskStatus, TimerSession
from todo_kalender.services.caldav import CalDAVObject, sync_caldav

SHORTCUT_VTODO = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Todo-Kalender Test//DE
BEGIN:VTODO
UID:shortcut-start-1
DTSTAMP:20260605T120000Z
SUMMARY:Shortcut direkt starten
STATUS:NEEDS-ACTION
X-TODO-KALENDER-START:TRUE
END:VTODO
END:VCALENDAR
"""


class FakeCalDAVClient:
    def __init__(self) -> None:
        self.puts: dict[str, str] = {}

    def ensure_collection(
        self,
        path: str,
        *,
        display_name: str,
        color: str | None,
        components: list[str],
    ) -> bool:
        return False

    def report_objects(self, path: str, component: str) -> list[CalDAVObject]:
        if path == "/tasks/inbox/" and component == "VTODO":
            return [
                CalDAVObject(
                    uid="shortcut-start-1",
                    href="/tasks/inbox/shortcut-start-1.ics",
                    etag=None,
                    calendar_data=SHORTCUT_VTODO,
                )
            ]
        return []

    def put_calendar_object(self, href: str, calendar_data: str, **_kwargs) -> None:
        self.puts[href] = calendar_data


def test_shortcut_vtodo_can_start_timer(client):
    client.post("/api/tasks", json={"title": "Inbox anlegen"})

    async def run_sync() -> tuple[dict, Task, TimerSession, FakeCalDAVClient]:
        from todo_kalender.database import async_session

        fake_client = FakeCalDAVClient()
        async with async_session() as db:
            stats = await sync_caldav(db, client=fake_client)
            task = (
                await db.execute(select(Task).where(Task.caldav_uid == "shortcut-start-1"))
            ).scalar_one()
            timer = (
                await db.execute(
                    select(TimerSession).where(
                        TimerSession.task_id == task.id,
                        TimerSession.stopped_at.is_(None),
                    )
                )
            ).scalar_one()
            return stats, task, timer, fake_client

    stats, task, timer, fake_client = asyncio.run(run_sync())

    assert stats["tasks_created_from_caldav"] == 1
    assert stats["tasks_started_from_caldav"] == 1
    assert task.title == "Shortcut direkt starten"
    assert task.status == TaskStatus.in_progress
    assert timer.task_id == task.id
    assert "/tasks/inbox/shortcut-start-1.ics" in fake_client.puts
    assert "X-TODO-KALENDER-START" not in fake_client.puts["/tasks/inbox/shortcut-start-1.ics"]
