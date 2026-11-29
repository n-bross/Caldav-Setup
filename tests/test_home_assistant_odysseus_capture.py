import asyncio

from sqlalchemy import select

from todo_kalender.config import get_settings
from todo_kalender.models import Task, TimerSession

HA_HEADERS = {"X-Todo-Kalender-Secret": "test-secret"}


def test_ha_capture_can_target_odysseus_caldav(client, monkeypatch):
    calls = []

    def fake_create_home_assistant_caldav_todo(**kwargs):
        calls.append(kwargs)
        return {"uid": "ha-test@todo-kalender", "href": "/tasks/odysseus/ha-test.ics"}

    monkeypatch.setenv("TODO_KALENDER_HOME_ASSISTANT_CAPTURE_TARGET", "odysseus_caldav")
    get_settings.cache_clear()

    from todo_kalender.routers import home_assistant

    monkeypatch.setattr(
        home_assistant,
        "create_home_assistant_caldav_todo",
        fake_create_home_assistant_caldav_todo,
    )

    response = client.post(
        "/api/ha/webhook/capture",
        headers=HA_HEADERS,
        json={"action": "capture", "text": "In Odysseus einsortieren"},
    )

    assert response.status_code == 200
    assert response.json()["target"] == "odysseus_caldav"
    assert response.json()["caldav"]["uid"] == "ha-test@todo-kalender"
    assert calls[0]["title"] == "In Odysseus einsortieren"
    assert calls[0]["start_requested"] is False

    async def task_count() -> int:
        from todo_kalender.database import async_session

        async with async_session() as db:
            result = await db.execute(
                select(Task).where(Task.title == "In Odysseus einsortieren")
            )
            return len(result.scalars().all())

    assert asyncio.run(task_count()) == 0


def test_ha_capture_start_keeps_local_timer_while_targeting_odysseus(client, monkeypatch):
    calls = []

    def fake_create_home_assistant_caldav_todo(**kwargs):
        calls.append(kwargs)
        return {"uid": "ha-start@todo-kalender", "href": "/tasks/odysseus/ha-start.ics"}

    monkeypatch.setenv("TODO_KALENDER_HOME_ASSISTANT_CAPTURE_TARGET", "odysseus_caldav")
    get_settings.cache_clear()

    from todo_kalender.routers import home_assistant

    monkeypatch.setattr(
        home_assistant,
        "create_home_assistant_caldav_todo",
        fake_create_home_assistant_caldav_todo,
    )

    response = client.post(
        "/api/ha/webhook/capture",
        headers=HA_HEADERS,
        json={"action": "capture_start", "text": "Jetzt starten"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["target"] == "odysseus_caldav"
    assert payload["task"]["title"] == "Jetzt starten"
    assert payload["task"]["status"] == "in_progress"
    assert payload["timer"]["task_id"] == payload["task"]["id"]
    assert calls[0]["start_requested"] is True

    async def running_timer() -> TimerSession:
        from todo_kalender.database import async_session

        async with async_session() as db:
            result = await db.execute(select(TimerSession).where(TimerSession.stopped_at.is_(None)))
            return result.scalar_one()

    assert asyncio.run(running_timer()).task_id == payload["task"]["id"]
