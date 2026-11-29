import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from todo_kalender.config import get_settings
from todo_kalender.models import Task, TaskStatus, TimerSession, User

HA_HEADERS = {"X-Todo-Kalender-Secret": "test-secret"}


def run_db(fn):
    async def runner():
        from todo_kalender.database import async_session

        async with async_session() as db:
            return await fn(db)

    return asyncio.run(runner())


def make_task(client, title="Aufgabe"):
    response = client.post("/api/tasks", json={"title": title})
    assert response.status_code == 201
    return response.json()


# --- auth -------------------------------------------------------------------------


def test_ha_routes_fail_closed_without_secret(client, monkeypatch):
    monkeypatch.delenv("TODO_KALENDER_HOME_ASSISTANT_WEBHOOK_SECRET")
    monkeypatch.setenv("TODO_KALENDER_HOME_ASSISTANT_WEBHOOK_SECRET", "")
    get_settings.cache_clear()
    assert client.get("/api/ha/suggestions").status_code == 503
    response = client.post("/api/ha/webhook/x", json={"action": "capture", "text": "x"})
    assert response.status_code == 503


def test_ha_secret_not_accepted_in_query(client):
    assert client.get("/api/ha/suggestions?secret=test-secret").status_code == 401
    assert client.get("/api/ha/suggestions", headers=HA_HEADERS).status_code == 200


def test_api_token_header_only_and_cors_preflight(client, monkeypatch):
    monkeypatch.setenv("TODO_KALENDER_API_TOKEN", "tok")
    get_settings.cache_clear()
    assert client.get("/api/tasks?token=tok").status_code == 401
    assert client.get("/api/tasks", headers={"X-Todo-Kalender-Token": "tok"}).status_code == 200
    preflight = client.options(
        "/api/tasks",
        headers={
            "Origin": "https://app.example",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-todo-kalender-token",
        },
    )
    assert preflight.status_code == 200


# --- validation / timezones -------------------------------------------------------


def test_focus_block_offsets_are_normalized_to_utc(client):
    response = client.post(
        "/api/focus-blocks",
        json={
            "title": "Block",
            "planned_start": "2026-06-01T09:00:00+02:00",
            "planned_end": "2026-06-01T10:00:00",  # naive = UTC
        },
    )
    assert response.status_code == 201, response.text
    block = response.json()
    assert datetime.fromisoformat(block["planned_start"]) == datetime(2026, 6, 1, 7, tzinfo=UTC)

    # One-field PATCH compares against the stored (UTC-aware) value without a 500.
    patched = client.patch(
        f"/api/focus-blocks/{block['id']}", json={"planned_end": "2026-06-01T11:30:00+02:00"}
    )
    assert patched.status_code == 200, patched.text
    assert datetime.fromisoformat(patched.json()["planned_end"]) == datetime(
        2026, 6, 1, 9, 30, tzinfo=UTC
    )
    bad = client.patch(
        f"/api/focus-blocks/{block['id']}", json={"planned_end": "2026-06-01T08:00:00+02:00"}
    )
    assert bad.status_code == 400


def test_patch_rejects_explicit_nulls_and_empty_ids(client):
    task = make_task(client)
    for body in ({"title": None}, {"status": None}, {"list_id": None}, {"list_id": ""}):
        assert client.patch(f"/api/tasks/{task['id']}", json=body).status_code == 422
    assert client.patch(f"/api/tasks/{task['id']}", json={"notes": None}).status_code == 200

    block = client.post(
        "/api/focus-blocks",
        json={"planned_start": "2026-06-01T09:00:00Z", "planned_end": "2026-06-01T10:00:00Z"},
    ).json()
    assert client.patch(
        f"/api/focus-blocks/{block['id']}", json={"planned_start": None}
    ).status_code == 422


def test_reference_validation(client):
    bad_space = client.post(
        "/api/focus-blocks",
        json={
            "space_id": "missing",
            "planned_start": "2026-06-01T09:00:00Z",
            "planned_end": "2026-06-01T10:00:00Z",
        },
    )
    assert bad_space.status_code == 404
    assert client.post(
        "/api/time-entries", json={"task_id": "missing", "duration_minutes": 5}
    ).status_code == 404
    assert client.post(
        "/api/time-entries",
        json={
            "duration_minutes": 5,
            "started_at": "2026-06-01T10:00:00Z",
            "ended_at": "2026-06-01T09:00:00Z",
        },
    ).status_code == 422
    assert client.post("/api/task-lists", json={"name": "X", "space_id": ""}).status_code == 422
    ha_log = client.post(
        "/api/ha/webhook/log",
        headers=HA_HEADERS,
        json={"action": "log", "task_id": "missing", "duration_minutes": 5},
    )
    assert ha_log.status_code == 404
    blank = client.post(
        "/api/ha/webhook/c", headers=HA_HEADERS, json={"action": "capture", "text": "   "}
    )
    assert blank.status_code == 400


def test_space_slug_limits_and_shared_namespace(client):
    long_name = "a" * 160
    response = client.post("/api/spaces", json={"name": long_name})
    assert response.status_code == 201, response.text
    assert len(response.json()["slug"]) <= 74

    assert client.post("/api/spaces", json={"name": "Privat"}).status_code == 201
    assert client.post("/api/spaces", json={"name": "Privat"}).status_code == 409
    # Task list at a space's collection path, and space at a task list's path.
    assert client.post("/api/task-lists", json={"name": "privat"}).status_code == 409
    assert client.post("/api/task-lists", json={"name": "Arbeit"}).status_code == 201
    assert client.post(
        "/api/spaces", json={"name": "Arbeit", "create_default_task_list": False}
    ).status_code == 409
    assert client.post("/api/task-lists", json={"name": "X", "kind": "inbox"}).status_code == 422
    assert client.post("/api/task-lists", json={"name": "inbox"}).status_code == 409


# --- timers -----------------------------------------------------------------------


def test_start_timer_validates_focus_block_even_with_task(client):
    task = make_task(client)
    response = client.post(
        "/api/timer/start", json={"task_id": task["id"], "focus_block_id": "missing"}
    )
    assert response.status_code == 404
    other = make_task(client, "Andere")
    block = client.post(
        "/api/focus-blocks",
        json={
            "task_id": task["id"],
            "planned_start": "2026-06-01T09:00:00Z",
            "planned_end": "2026-06-01T10:00:00Z",
        },
    ).json()
    conflict = client.post(
        "/api/timer/start", json={"task_id": other["id"], "focus_block_id": block["id"]}
    )
    assert conflict.status_code == 409
    started = client.post("/api/timer/start", json={"focus_block_id": block["id"]})
    assert started.json()["task_id"] == task["id"]


def test_single_running_timer_enforced_by_database(client):
    async def insert_two(db):
        db.add(TimerSession())
        await db.flush()
        db.add(TimerSession())
        with pytest.raises(IntegrityError):
            await db.flush()

    run_db(insert_two)


def test_stale_ha_notification_does_not_stop_other_timer(client):
    first = make_task(client, "Erste")
    second = make_task(client, "Zweite")
    client.post("/api/timer/start", json={"task_id": second["id"]})

    stale = client.post(
        "/api/ha/webhook/focus",
        headers=HA_HEADERS,
        json={"action": "stop_done", "task_id": first["id"]},
    )
    assert stale.status_code == 409
    pause = client.post(
        "/api/ha/webhook/focus",
        headers=HA_HEADERS,
        json={"action": "pause", "task_id": first["id"]},
    )
    assert pause.status_code == 409
    current = client.get("/api/timer/current").json()
    assert current["task_id"] == second["id"]
    assert client.get(f"/api/tasks/{first['id']}").json()["status"] == "open"


def test_savepoint_recovers_from_duplicate_default_user(client):
    async def scenario(db):
        from todo_kalender.services.defaults import get_or_create_default_user

        existing = await get_or_create_default_user(db)
        await db.commit()
        # Simulate losing the race: insert attempt collides, the winner is re-read.
        duplicate = User(username=existing.username, display_name="x")
        try:
            async with db.begin_nested():
                db.add(duplicate)
        except IntegrityError:
            pass
        user = await get_or_create_default_user(db)
        assert user.id == existing.id
        await db.commit()

    run_db(scenario)


# --- CalDAV -----------------------------------------------------------------------

VTODO = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//DE
BEGIN:VTODO
UID:{uid}
DTSTAMP:20200101T000000Z
LAST-MODIFIED:{modified}
SUMMARY:{summary}
STATUS:{status}
{extra}END:VTODO
END:VCALENDAR
"""


class FakeClient:
    def __init__(self, objects=None, fail_report=()):
        self.objects = objects or {}
        self.fail_report = set(fail_report)
        self.puts: dict[str, dict] = {}
        self.fail_puts = False

    def ensure_collection(self, path, **_):
        return False

    def report_objects(self, path, component):
        from todo_kalender.services.caldav import CalDAVError

        if path in self.fail_report:
            raise CalDAVError(f"REPORT {path} failed with HTTP 503")
        return list(self.objects.get((path, component), []))

    def put_calendar_object(self, href, calendar_data, **kwargs):
        if self.fail_puts:
            raise RuntimeError("boom")
        self.puts[href] = {"data": calendar_data, **kwargs}


def vtodo(uid, *, summary="Remote", status="NEEDS-ACTION", modified="20200101T000000Z", extra=""):
    from todo_kalender.services.caldav import CalDAVObject

    data = VTODO.format(uid=uid, summary=summary, status=status, modified=modified, extra=extra)
    return CalDAVObject(uid=uid, href=f"/tasks/inbox/{uid}.ics", etag='"e1"', calendar_data=data)


def sync(fake):
    from todo_kalender.services.caldav import sync_caldav

    return run_db(lambda db: sync_caldav(db, client=fake))


def test_report_failure_skips_push_to_that_collection(client):
    make_task(client)
    fake = FakeClient(fail_report={"/tasks/inbox/"})
    stats = sync(fake)
    assert stats["errors"]
    assert not any(href.startswith("/tasks/inbox/") for href in fake.puts)
    assert stats["tasks_pushed"] == 0


def test_older_remote_does_not_revert_local_change_and_uses_if_match(client):
    task = make_task(client)
    sync(FakeClient())  # first export
    client.post(f"/api/tasks/{task['id']}/complete")
    uid = f"task-{task['id']}@todo-kalender"
    remote = vtodo(uid, extra=f"X-ADHD-TASK-ID:{task['id']}\n")
    remote.href = "/tasks/inbox/" + uid.replace("@", "%40") + ".ics"
    fake = FakeClient({("/tasks/inbox/", "VTODO"): [remote]})
    sync(fake)
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "done"
    put = fake.puts[remote.href]
    assert "STATUS:COMPLETED" in put["data"]
    assert put["if_match"] == '"e1"'


def test_newer_remote_wins(client):
    task = make_task(client)
    sync(FakeClient())
    uid = f"task-{task['id']}@todo-kalender"
    future = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y%m%dT%H%M%SZ")
    remote = vtodo(uid, summary="Remote edit", modified=future)
    remote.href = "/tasks/inbox/" + uid.replace("@", "%40") + ".ics"
    sync(FakeClient({("/tasks/inbox/", "VTODO"): [remote]}))
    assert client.get(f"/api/tasks/{task['id']}").json()["title"] == "Remote edit"


def test_in_progress_round_trips_and_duplicate_task_id_is_ignored(client):
    task = make_task(client, "Original")
    client.post("/api/timer/start", json={"task_id": task["id"]})
    fake = FakeClient()
    sync(fake)
    exported = next(iter(fake.puts.values()))["data"]
    assert "STATUS:IN-PROCESS" in exported

    future = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y%m%dT%H%M%SZ")
    duplicate = vtodo(
        "copy-with-new-uid",
        summary="Kopie",
        status="IN-PROCESS",
        modified=future,
        extra=f"X-ADHD-TASK-ID:{task['id']}\n",
    )
    sync(FakeClient({("/tasks/inbox/", "VTODO"): [duplicate]}))
    assert client.get(f"/api/tasks/{task['id']}").json()["title"] == "Original"
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "in_progress"

    titles = run_db(lambda db: _titles(db))
    assert sorted(titles) == ["Kopie", "Original"]


async def _titles(db):
    return list((await db.execute(select(Task.title))).scalars())


def test_malformed_object_is_isolated_and_completed_start_flag_ignored(client):
    make_task(client)
    bad = vtodo("bad", extra="PRIORITY:1\nPRIORITY:2\n")
    done_start = vtodo("done-start", status="COMPLETED", extra="X-TODO-KALENDER-START:TRUE\n")
    good = vtodo("good", summary="Gut")
    stats = sync(FakeClient({("/tasks/inbox/", "VTODO"): [bad, done_start, good]}))
    assert any("bad" in error for error in stats["errors"])
    assert stats["tasks_started_from_caldav"] == 0

    async def check(db):
        good_task = (await db.execute(select(Task).where(Task.caldav_uid == "good"))).scalar_one()
        assert good_task.title == "Gut"
        done = (await db.execute(select(Task).where(Task.caldav_uid == "done-start"))).scalar_one()
        assert done.status == TaskStatus.done

    run_db(check)


def test_failed_puts_are_not_counted(client):
    make_task(client)
    fake = FakeClient()
    fake.fail_puts = True
    stats = sync(fake)
    assert stats["tasks_pushed"] == 0
    assert stats["errors"]


def test_normalize_href_rejects_foreign_origin(monkeypatch):
    from todo_kalender.config import Settings
    from todo_kalender.services.caldav import CalDAVClient, CalDAVError

    settings = Settings(caldav_url="http://radicale:5232/dav", caldav_password="pw")
    client = CalDAVClient(settings)
    assert client.normalize_href("http://radicale:5232/dav/tasks/a.ics") == "/tasks/a.ics"
    assert client.normalize_href("/dav/tasks/a.ics") == "/tasks/a.ics"
    assert client.normalize_href("https://evil.example/tasks/a.ics") is None

    with pytest.raises(CalDAVError):
        CalDAVClient(Settings(caldav_password="changeme"))
