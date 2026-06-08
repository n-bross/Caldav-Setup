import base64
import html
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time
from xml.etree import ElementTree as ET

from icalendar import Calendar, Event, Todo, vRecur
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.config import Settings, get_settings
from todo_kalender.models import (
    FocusBlock,
    FocusBlockStatus,
    Space,
    Task,
    TaskList,
    TaskStatus,
    TimeEntry,
)
from todo_kalender.services.defaults import get_or_create_default_user
from todo_kalender.services.timers import start_timer
from todo_kalender.utils import collection_path


@dataclass
class CalDAVObject:
    uid: str
    href: str
    etag: str | None
    calendar_data: str


@dataclass
class SyncStats:
    dry_run: bool = False
    collections_checked: int = 0
    collections_created: int = 0
    tasks_pulled: int = 0
    tasks_created_from_caldav: int = 0
    tasks_started_from_caldav: int = 0
    tasks_pushed: int = 0
    focus_blocks_pulled: int = 0
    focus_blocks_pushed: int = 0
    time_entries_pushed: int = 0
    errors: list[str] | None = None

    def to_dict(self) -> dict:
        data = asdict(self)
        data["errors"] = data["errors"] or []
        return data

    def add_error(self, message: str) -> None:
        if self.errors is None:
            self.errors = []
        self.errors.append(message)


class CalDAVClient:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.base_url = self.settings.caldav_url.rstrip("/")
        auth = f"{self.settings.caldav_user}:{self.settings.caldav_password}".encode()
        self.auth_header = f"Basic {base64.b64encode(auth).decode()}"

    def request(
        self,
        method: str,
        path: str,
        *,
        body: str | bytes | None = None,
        content_type: str | None = None,
        depth: int | None = None,
    ) -> tuple[int, str]:
        url = self.base_url + path
        headers = {"Authorization": self.auth_header}
        if content_type:
            headers["Content-Type"] = content_type
        if depth is not None:
            headers["Depth"] = str(depth)

        data = body.encode("utf-8") if isinstance(body, str) else body
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.settings.caldav_timeout_seconds) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            content = exc.read().decode("utf-8") if exc.fp else ""
            return exc.code, content

    def ensure_collection(
        self,
        path: str,
        *,
        display_name: str,
        color: str | None,
        components: list[str],
    ) -> bool:
        status, _ = self.request("PROPFIND", path, depth=0)
        if status in {200, 207}:
            return False

        component_xml = "\n".join(
            f'        <C:comp name="{html.escape(component)}"/>' for component in components
        )
        color_xml = (
            f"<ICAL:calendar-color>{html.escape(color)}</ICAL:calendar-color>" if color else ""
        )
        body = f"""<?xml version="1.0" encoding="UTF-8"?>
<C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:ICAL="http://apple.com/ns/ical/">
  <D:set>
    <D:prop>
      <D:displayname>{html.escape(display_name)}</D:displayname>
      {color_xml}
      <C:supported-calendar-component-set>
{component_xml}
      </C:supported-calendar-component-set>
    </D:prop>
  </D:set>
</C:mkcalendar>"""
        create_status, create_response = self.request(
            "MKCALENDAR",
            path,
            body=body,
            content_type="application/xml; charset=utf-8",
        )
        if create_status not in {200, 201, 204}:
            raise RuntimeError(f"MKCALENDAR {path} failed with {create_status}: {create_response}")
        return True

    def put_calendar_object(self, href: str, calendar_data: str) -> None:
        status, response = self.request(
            "PUT",
            href,
            body=calendar_data,
            content_type="text/calendar; charset=utf-8",
        )
        if status not in {200, 201, 204}:
            raise RuntimeError(f"PUT {href} failed with {status}: {response}")

    def report_objects(self, path: str, component: str) -> list[CalDAVObject]:
        body = f"""<?xml version="1.0" encoding="UTF-8"?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop>
    <D:getetag/>
    <C:calendar-data/>
  </D:prop>
  <C:filter>
    <C:comp-filter name="VCALENDAR">
      <C:comp-filter name="{component}"/>
    </C:comp-filter>
  </C:filter>
</C:calendar-query>"""
        status, response = self.request(
            "REPORT",
            path,
            body=body,
            content_type="application/xml; charset=utf-8",
            depth=1,
        )
        if status not in {200, 207}:
            return []
        return parse_multistatus(response)


def parse_multistatus(response: str) -> list[CalDAVObject]:
    objects: list[CalDAVObject] = []
    try:
        root = ET.fromstring(response)
    except ET.ParseError:
        return objects

    for resp in root.findall(".//{DAV:}response"):
        href = resp.findtext("{DAV:}href", "")
        etag = resp.findtext(".//{DAV:}getetag")
        calendar_data = resp.findtext(".//{urn:ietf:params:xml:ns:caldav}calendar-data", "")
        if not calendar_data:
            continue
        uid = ""
        try:
            cal = Calendar.from_ical(calendar_data)
            for component in cal.walk():
                if component.name in {"VTODO", "VEVENT"}:
                    uid = str(component.get("UID", ""))
                    break
        except ValueError:
            continue
        if uid:
            objects.append(CalDAVObject(uid=uid, href=href, etag=etag, calendar_data=calendar_data))
    return objects


async def sync_caldav(
    db: AsyncSession,
    *,
    dry_run: bool = False,
    pull: bool = True,
    push: bool = True,
    client: CalDAVClient | None = None,
) -> dict:
    settings = get_settings()
    user = await get_or_create_default_user(db)
    stats = SyncStats(dry_run=dry_run)
    client = client or (None if dry_run else CalDAVClient(settings))

    spaces = (await db.execute(select(Space).where(Space.active.is_(True)))).scalars().all()
    task_lists = (
        await db.execute(select(TaskList).where(TaskList.sync_enabled.is_(True)))
    ).scalars().all()
    time_log_path = collection_path(user.username, settings.caldav_time_log_collection_slug)
    collection_specs = [
        *[
            (space.event_collection_path, space.name, space.color, ["VEVENT"])
            for space in spaces
        ],
        *[
            (task_list.caldav_collection_path, task_list.name, task_list.color, ["VTODO"])
            for task_list in task_lists
        ],
        (time_log_path, "Zeitlog", "#4C9F70", ["VEVENT"]),
    ]

    for path, name, color, components in collection_specs:
        stats.collections_checked += 1
        if dry_run:
            continue
        try:
            if client and client.ensure_collection(
                path,
                display_name=name,
                color=color,
                components=components,
            ):
                stats.collections_created += 1
        except Exception as exc:  # noqa: BLE001
            stats.add_error(str(exc))

    if pull and client and not dry_run:
        await pull_tasks_from_caldav(db, client, task_lists, stats)
        await pull_focus_blocks_from_caldav(db, client, spaces, stats)

    if push:
        tasks = (await db.execute(select(Task))).scalars().all()
        focus_blocks = (await db.execute(select(FocusBlock))).scalars().all()
        time_entries = (
            await db.execute(
                select(TimeEntry).where(
                    TimeEntry.started_at.is_not(None),
                    TimeEntry.ended_at.is_not(None),
                )
            )
        ).scalars().all()
        lists_by_id = {task_list.id: task_list for task_list in task_lists}
        spaces_by_id = {space.id: space for space in spaces}
        await push_tasks_to_caldav(db, client, lists_by_id, tasks, stats, dry_run=dry_run)
        await push_focus_blocks_to_caldav(
            db,
            client,
            spaces_by_id,
            focus_blocks,
            stats,
            dry_run=dry_run,
        )
        await push_time_entries_to_caldav(
            client,
            time_log_path,
            time_entries,
            stats,
            dry_run=dry_run,
        )

    if not dry_run:
        await db.commit()
    return stats.to_dict()


async def pull_tasks_from_caldav(
    db: AsyncSession,
    client: CalDAVClient,
    task_lists: list[TaskList],
    stats: SyncStats,
) -> None:
    for task_list in task_lists:
        try:
            objects = client.report_objects(task_list.caldav_collection_path, "VTODO")
        except Exception as exc:  # noqa: BLE001
            stats.add_error(str(exc))
            continue

        for obj in objects:
            parsed = parse_vtodo(obj)
            if not parsed:
                continue
            task = await find_task_for_caldav_object(db, parsed["uid"], parsed.get("task_id"))
            previous_status = task.status if task else None
            if not task:
                task = Task(
                    list_id=task_list.id,
                    title=parsed["title"],
                    source="caldav",
                    caldav_uid=parsed["uid"],
                    caldav_href=obj.href,
                )
                db.add(task)
                stats.tasks_created_from_caldav += 1

            task.title = parsed["title"]
            task.notes = parsed.get("notes")
            task.status = parsed["status"]
            task.due_at = parsed.get("due_at")
            task.priority = parsed.get("priority", 0)
            task.rrule = parsed.get("rrule")
            task.caldav_uid = parsed["uid"]
            task.caldav_href = obj.href
            task.updated_at = datetime.now(UTC)
            stats.tasks_pulled += 1

            if parsed.get("start_requested") and previous_status not in {
                TaskStatus.in_progress,
                TaskStatus.done,
            }:
                await db.flush()
                await start_timer(db, task_id=task.id)
                stats.tasks_started_from_caldav += 1


async def find_task_for_caldav_object(
    db: AsyncSession,
    uid: str,
    task_id: str | None,
) -> Task | None:
    if task_id:
        task = await db.get(Task, task_id)
        if task:
            return task
    result = await db.execute(select(Task).where(Task.caldav_uid == uid))
    return result.scalar_one_or_none()


async def pull_focus_blocks_from_caldav(
    db: AsyncSession,
    client: CalDAVClient,
    spaces: list[Space],
    stats: SyncStats,
) -> None:
    for space in spaces:
        try:
            objects = client.report_objects(space.event_collection_path, "VEVENT")
        except Exception as exc:  # noqa: BLE001
            stats.add_error(str(exc))
            continue
        for obj in objects:
            parsed = parse_vevent(obj)
            if not parsed or not parsed.get("focus_block_id"):
                continue
            block = await db.get(FocusBlock, parsed["focus_block_id"])
            if not block:
                continue
            block.title = parsed["title"]
            block.planned_start = parsed["start"]
            block.planned_end = parsed["end"]
            block.caldav_uid = parsed["uid"]
            block.caldav_href = obj.href
            block.updated_at = datetime.now(UTC)
            stats.focus_blocks_pulled += 1


async def push_tasks_to_caldav(
    db: AsyncSession,
    client: CalDAVClient | None,
    lists_by_id: dict[str, TaskList],
    tasks: list[Task],
    stats: SyncStats,
    *,
    dry_run: bool,
) -> None:
    for task in tasks:
        task_list = lists_by_id.get(task.list_id)
        if not task_list:
            continue
        uid = task.caldav_uid or f"task-{task.id}@todo-kalender"
        href = task.caldav_href or object_href(task_list.caldav_collection_path, uid)
        if not dry_run and not task.caldav_uid:
            task.caldav_uid = uid
        calendar_data = task_to_ical(task)
        stats.tasks_pushed += 1
        if dry_run or not client:
            continue
        try:
            client.put_calendar_object(href, calendar_data)
            task.caldav_href = href
        except Exception as exc:  # noqa: BLE001
            stats.add_error(str(exc))
    await db.flush()


async def push_focus_blocks_to_caldav(
    db: AsyncSession,
    client: CalDAVClient | None,
    spaces_by_id: dict[str, Space],
    focus_blocks: list[FocusBlock],
    stats: SyncStats,
    *,
    dry_run: bool,
) -> None:
    for block in focus_blocks:
        if not block.space_id:
            continue
        space = spaces_by_id.get(block.space_id)
        if not space:
            continue
        uid = block.caldav_uid or f"focus-{block.id}@todo-kalender"
        href = block.caldav_href or object_href(space.event_collection_path, uid)
        if not dry_run and not block.caldav_uid:
            block.caldav_uid = uid
        stats.focus_blocks_pushed += 1
        if dry_run or not client:
            continue
        try:
            client.put_calendar_object(href, focus_block_to_ical(block))
            block.caldav_href = href
        except Exception as exc:  # noqa: BLE001
            stats.add_error(str(exc))
    await db.flush()


async def push_time_entries_to_caldav(
    client: CalDAVClient | None,
    time_log_path: str,
    time_entries: list[TimeEntry],
    stats: SyncStats,
    *,
    dry_run: bool,
) -> None:
    for entry in time_entries:
        if not entry.started_at or not entry.ended_at:
            continue
        uid = f"time-{entry.id}@todo-kalender"
        href = object_href(time_log_path, uid)
        stats.time_entries_pushed += 1
        if dry_run or not client:
            continue
        try:
            client.put_calendar_object(href, time_entry_to_ical(entry, uid))
        except Exception as exc:  # noqa: BLE001
            stats.add_error(str(exc))


def object_href(collection: str, uid: str) -> str:
    safe_uid = urllib.parse.quote(uid, safe="")
    return f"{collection.rstrip('/')}/{safe_uid}.ics"


def task_to_ical(task: Task) -> str:
    cal = base_calendar()
    todo = Todo()
    todo.add("uid", task.caldav_uid or f"task-{task.id}@todo-kalender")
    todo.add("dtstamp", datetime.now(UTC))
    todo.add("created", aware_utc(task.created_at))
    todo.add("last-modified", aware_utc(task.updated_at))
    todo.add("summary", task.title)
    todo.add("status", "COMPLETED" if task.status == TaskStatus.done else "NEEDS-ACTION")
    todo.add("priority", task.priority)
    todo.add("x-adhd-task-id", task.id)
    todo.add("x-adhd-estimate-minutes", str(task.estimate_minutes))
    if task.notes:
        todo.add("description", task.notes)
    if task.due_at:
        todo.add("due", aware_utc(task.due_at))
    if task.first_step:
        todo.add("x-adhd-first-step", task.first_step)
    if task.energy_required:
        todo.add("x-adhd-energy-required", str(task.energy_required))
    if task.rrule:
        try:
            todo.add("rrule", vRecur.from_ical(task.rrule))
        except ValueError:
            todo.add("x-adhd-rrule-raw", task.rrule)
    if task.status == TaskStatus.done:
        todo.add("completed", aware_utc(task.updated_at))
        todo.add("percent-complete", 100)
    cal.add_component(todo)
    return cal.to_ical().decode("utf-8")


def focus_block_to_ical(block: FocusBlock) -> str:
    cal = base_calendar()
    event = Event()
    event.add("uid", block.caldav_uid or f"focus-{block.id}@todo-kalender")
    event.add("dtstamp", datetime.now(UTC))
    event.add("summary", block.title)
    event.add("dtstart", aware_utc(block.planned_start))
    event.add("dtend", aware_utc(block.planned_end))
    event.add("transp", "OPAQUE")
    event.add("x-adhd-block-id", block.id)
    event.add("x-adhd-block-kind", "planned")
    if block.task_id:
        event.add("x-adhd-task-id", block.task_id)
    if block.status == FocusBlockStatus.skipped:
        event.add("status", "CANCELLED")
    else:
        event.add("status", "CONFIRMED")
    cal.add_component(event)
    return cal.to_ical().decode("utf-8")


def time_entry_to_ical(entry: TimeEntry, uid: str) -> str:
    cal = base_calendar()
    event = Event()
    event.add("uid", uid)
    event.add("dtstamp", datetime.now(UTC))
    event.add("summary", "Zeitlog")
    event.add("dtstart", aware_utc(entry.started_at))
    event.add("dtend", aware_utc(entry.ended_at))
    event.add("transp", "OPAQUE")
    event.add("x-adhd-time-entry-id", entry.id)
    event.add("x-adhd-block-kind", "actual")
    event.add("description", entry.note or f"{entry.duration_minutes} Minuten")
    if entry.task_id:
        event.add("x-adhd-task-id", entry.task_id)
    if entry.focus_block_id:
        event.add("x-adhd-focus-block-id", entry.focus_block_id)
    cal.add_component(event)
    return cal.to_ical().decode("utf-8")


def create_home_assistant_caldav_todo(
    *,
    title: str,
    event_type: str,
    action: str,
    start_requested: bool = False,
    notes: str | None = None,
    client: CalDAVClient | None = None,
) -> dict:
    settings = get_settings()
    target_path = settings.home_assistant_caldav_collection_path
    client = client or CalDAVClient(settings)
    client.ensure_collection(
        target_path,
        display_name="Odysseus Todos",
        color="#C06C3E",
        components=["VTODO"],
    )

    uid = f"ha-{uuid.uuid4()}@todo-kalender"
    href = object_href(target_path, uid)
    client.put_calendar_object(
        href,
        home_assistant_todo_to_ical(
            uid=uid,
            title=title,
            event_type=event_type,
            action=action,
            start_requested=start_requested,
            notes=notes,
        ),
    )
    return {"uid": uid, "href": href, "collection_path": target_path}


def home_assistant_todo_to_ical(
    *,
    uid: str,
    title: str,
    event_type: str,
    action: str,
    start_requested: bool,
    notes: str | None,
) -> str:
    cal = base_calendar()
    todo = Todo()
    now = datetime.now(UTC)
    todo.add("uid", uid)
    todo.add("dtstamp", now)
    todo.add("created", now)
    todo.add("last-modified", now)
    todo.add("summary", title)
    todo.add("status", "NEEDS-ACTION")
    todo.add("x-home-assistant-capture", "TRUE")
    todo.add("x-home-assistant-event-type", event_type)
    todo.add("x-home-assistant-action", action)
    if start_requested:
        todo.add("x-todo-kalender-start", "TRUE")
    description_parts = [
        "Quelle: Home Assistant",
        f"Event: {event_type}",
        f"Action: {action}",
    ]
    if notes:
        description_parts.extend(["", notes])
    todo.add("description", "\n".join(description_parts))
    cal.add_component(todo)
    return cal.to_ical().decode("utf-8")


def base_calendar() -> Calendar:
    cal = Calendar()
    cal.add("prodid", "-//Todo-Kalender//ADHD Orchestrator//DE")
    cal.add("version", "2.0")
    return cal


def parse_vtodo(obj: CalDAVObject) -> dict | None:
    try:
        cal = Calendar.from_ical(obj.calendar_data)
    except ValueError:
        return None
    for component in cal.walk("VTODO"):
        uid = str(component.get("uid", obj.uid))
        title = str(component.get("summary", "Unbenannte Aufgabe"))
        status_raw = str(component.get("status", "NEEDS-ACTION")).upper()
        status = TaskStatus.done if status_raw == "COMPLETED" else TaskStatus.open
        priority = int(component.get("priority", 0) or 0)
        rrule = component.get("rrule")
        return {
            "uid": uid,
            "task_id": prop_text(component, "x-adhd-task-id"),
            "title": title,
            "notes": prop_text(component, "description"),
            "status": status,
            "due_at": decoded_datetime(component, "due"),
            "priority": priority,
            "rrule": rrule.to_ical().decode("utf-8") if rrule else None,
            "start_requested": prop_bool(component, "x-todo-kalender-start")
            or prop_bool(component, "x-adhd-start"),
        }
    return None


def parse_vevent(obj: CalDAVObject) -> dict | None:
    try:
        cal = Calendar.from_ical(obj.calendar_data)
    except ValueError:
        return None
    for component in cal.walk("VEVENT"):
        start = decoded_datetime(component, "dtstart")
        end = decoded_datetime(component, "dtend")
        if not start or not end:
            continue
        return {
            "uid": str(component.get("uid", obj.uid)),
            "focus_block_id": prop_text(component, "x-adhd-block-id"),
            "title": str(component.get("summary", "Fokusblock")),
            "start": start,
            "end": end,
        }
    return None


def decoded_datetime(component, prop_name: str) -> datetime | None:
    try:
        value = component.decoded(prop_name)
    except (KeyError, ValueError):
        return None
    if isinstance(value, datetime):
        return aware_utc(value)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=UTC)
    return None


def prop_text(component, prop_name: str) -> str | None:
    value = component.get(prop_name)
    return str(value) if value is not None else None


def prop_bool(component, prop_name: str) -> bool:
    value = prop_text(component, prop_name)
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "y", "start"}


def aware_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
