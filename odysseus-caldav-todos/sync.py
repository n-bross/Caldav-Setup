from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib import error, parse, request
from xml.etree import ElementTree as ET

from dateutil import parser as date_parser
from icalendar import Calendar, Todo

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("odysseus-caldav-todos")


@dataclass(frozen=True)
class Config:
    db_path: str
    owner: str
    sync_owners: tuple[str, ...]
    note_types: tuple[str, ...]
    collection_url: str
    username: str
    password: str
    interval_seconds: int
    timeout_seconds: float

    @classmethod
    def from_env(cls) -> Config:
        return cls(
            db_path=os.getenv("ODYSSEUS_DB_PATH", "/odysseus-data/app.db"),
            owner=os.getenv("ODYSSEUS_OWNER", "nbross").strip() or "nbross",
            sync_owners=csv_env("ODYSSEUS_SYNC_OWNERS", "nbross,api"),
            note_types=csv_env("ODYSSEUS_NOTE_TYPES", "todo,task,checklist"),
            collection_url=os.environ["CALDAV_COLLECTION_URL"].rstrip("/") + "/",
            username=os.environ["CALDAV_USERNAME"],
            password=os.environ["CALDAV_PASSWORD"],
            interval_seconds=int(os.getenv("SYNC_INTERVAL_SECONDS", "60")),
            timeout_seconds=float(os.getenv("CALDAV_TIMEOUT_SECONDS", "15")),
        )


@dataclass(frozen=True)
class Note:
    id: str
    owner: str | None
    title: str
    content: str
    items: list[dict[str, Any]]
    note_type: str
    label: str | None
    archived: bool
    due_date: str | None
    source: str | None
    sort_order: int


@dataclass(frozen=True)
class LocalTodo:
    uid: str
    note_id: str
    item_key: str | None
    item_index: int | None
    title: str
    description: str
    due: datetime | date | None
    completed: bool
    local_hash: str


@dataclass(frozen=True)
class RemoteTodo:
    uid: str
    href: str
    etag: str | None
    title: str
    description: str
    due: datetime | date | None
    completed: bool
    remote_hash: str


class CalDAVClient:
    def __init__(self, config: Config) -> None:
        self.config = config
        auth = f"{config.username}:{config.password}".encode()
        self.auth_header = f"Basic {base64.b64encode(auth).decode()}"

    def request(
        self,
        method: str,
        url: str,
        *,
        body: str | bytes | None = None,
        content_type: str | None = None,
        depth: int | None = None,
    ) -> tuple[int, str]:
        headers = {"Authorization": self.auth_header}
        if content_type:
            headers["Content-Type"] = content_type
        if depth is not None:
            headers["Depth"] = str(depth)
        data = body.encode("utf-8") if isinstance(body, str) else body
        req = request.Request(url, data=data, headers=headers, method=method)
        try:
            with request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                return resp.status, resp.read().decode("utf-8")
        except error.HTTPError as exc:
            content = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            return exc.code, content

    def ensure_collection(self) -> None:
        status, _ = self.request("PROPFIND", self.config.collection_url, depth=0)
        if status in {200, 207}:
            return
        body = """<?xml version="1.0" encoding="UTF-8"?>
<C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:set>
    <D:prop>
      <D:displayname>Odysseus Todos</D:displayname>
      <C:supported-calendar-component-set>
        <C:comp name="VTODO"/>
      </C:supported-calendar-component-set>
    </D:prop>
  </D:set>
</C:mkcalendar>"""
        create_status, response = self.request(
            "MKCALENDAR",
            self.config.collection_url,
            body=body,
            content_type="application/xml; charset=utf-8",
        )
        if create_status not in {200, 201, 204}:
            raise RuntimeError(f"MKCALENDAR failed with HTTP {create_status}: {response[:200]}")

    def list_vtodos(self) -> list[RemoteTodo]:
        body = """<?xml version="1.0" encoding="UTF-8"?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop>
    <D:getetag/>
    <C:calendar-data/>
  </D:prop>
  <C:filter>
    <C:comp-filter name="VCALENDAR">
      <C:comp-filter name="VTODO"/>
    </C:comp-filter>
  </C:filter>
</C:calendar-query>"""
        status, response = self.request(
            "REPORT",
            self.config.collection_url,
            body=body,
            content_type="application/xml; charset=utf-8",
            depth=1,
        )
        if status not in {200, 207}:
            raise RuntimeError(f"REPORT failed with HTTP {status}: {response[:200]}")
        return parse_multistatus(response)

    def put_vtodo(self, todo: LocalTodo) -> None:
        href = object_url(self.config.collection_url, todo.uid)
        status, response = self.request(
            "PUT",
            href,
            body=local_todo_to_ical(todo),
            content_type="text/calendar; charset=utf-8",
        )
        if status not in {200, 201, 204}:
            raise RuntimeError(f"PUT {todo.uid} failed with HTTP {status}: {response[:200]}")


def csv_env(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, default)
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def db_connect(config: Config) -> sqlite3.Connection:
    path = Path(config.db_path)
    if not path.is_file():
        raise FileNotFoundError(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma busy_timeout = 5000")
    ensure_mapping_table(conn)
    return conn


def ensure_mapping_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        create table if not exists caldav_todo_sync (
            uid text primary key,
            note_id text not null,
            item_key text,
            item_index integer,
            href text,
            etag text,
            last_local_hash text,
            last_remote_hash text,
            origin text not null default 'odysseus',
            created_at text not null,
            updated_at text not null
        )
        """
    )
    conn.execute(
        "create index if not exists ix_caldav_todo_sync_note on caldav_todo_sync(note_id)"
    )
    conn.commit()


def load_notes(conn: sqlite3.Connection, config: Config) -> list[Note]:
    note_type_placeholders = ",".join("?" for _ in config.note_types)
    owner_placeholders = ",".join("?" for _ in config.sync_owners)
    query = f"""
        select distinct n.*
        from notes n
        left join caldav_todo_sync m on m.note_id = n.id
        where n.note_type in ({note_type_placeholders})
          and coalesce(n.owner, '') in ({owner_placeholders})
          and (coalesce(n.archived, 0) = 0 or m.uid is not null)
        order by n.updated_at desc
    """
    rows = conn.execute(query, (*config.note_types, *config.sync_owners)).fetchall()
    return [note_from_row(row) for row in rows]


def note_from_row(row: sqlite3.Row) -> Note:
    return Note(
        id=str(row["id"]),
        owner=row["owner"],
        title=str(row["title"] or ""),
        content=str(row["content"] or ""),
        items=parse_items(row["items"]),
        note_type=str(row["note_type"] or "note"),
        label=row["label"],
        archived=bool(row["archived"]),
        due_date=row["due_date"],
        source=row["source"],
        sort_order=int(row["sort_order"] or 0),
    )


def parse_items(raw: str | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    items: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict):
            items.append(item)
        elif isinstance(item, str):
            items.append({"id": stable_item_key(item), "text": item, "done": False})
    return items


def load_note_uid_overrides(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute(
        """
        select note_id, uid
        from caldav_todo_sync
        where origin = 'caldav'
        order by created_at
        """
    ).fetchall()
    overrides: dict[str, str] = {}
    for row in rows:
        overrides.setdefault(str(row["note_id"]), str(row["uid"]))
    return overrides


def local_todos_for_notes(notes: list[Note], uid_overrides: dict[str, str]) -> list[LocalTodo]:
    todos: list[LocalTodo] = []
    for note in notes:
        uid_override = uid_overrides.get(note.id)
        if note.source == "caldav" and not uid_override:
            continue
        if note.items:
            if note.source == "caldav":
                continue
            for index, item in enumerate(note.items):
                title = item_title(item)
                if not title:
                    continue
                item_key = str(item.get("id") or index)
                todos.append(
                    build_local_todo(
                        uid=f"odysseus-note-{note.id}-item-{safe_uid_part(item_key)}@odysseus",
                        note=note,
                        title=title,
                        completed=note.archived or item_done(item),
                        item_key=item_key,
                        item_index=index,
                    )
                )
            continue

        title = note.title.strip() or first_content_line(note.content) or "Odysseus Aufgabe"
        todos.append(
            build_local_todo(
                uid=uid_override or f"odysseus-note-{note.id}@odysseus",
                note=note,
                title=title,
                completed=note.archived,
                item_key=None,
                item_index=None,
            )
        )
    return todos


def build_local_todo(
    *,
    uid: str,
    note: Note,
    title: str,
    completed: bool,
    item_key: str | None,
    item_index: int | None,
) -> LocalTodo:
    description = note_description(note)
    due = parse_due(note.due_date)
    payload = {
        "title": title,
        "description": description,
        "due": due.isoformat() if due else None,
        "completed": completed,
    }
    return LocalTodo(
        uid=uid,
        note_id=note.id,
        item_key=item_key,
        item_index=item_index,
        title=title[:255],
        description=description,
        due=due,
        completed=completed,
        local_hash=stable_hash(payload),
    )


def item_title(item: dict[str, Any]) -> str:
    return str(item.get("text") or item.get("title") or item.get("label") or "").strip()


def item_done(item: dict[str, Any]) -> bool:
    value = item.get("done", item.get("checked", item.get("completed", False)))
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "done", "completed"}


def first_content_line(content: str) -> str:
    return next((line.strip() for line in content.splitlines() if line.strip()), "")


def note_description(note: Note) -> str:
    parts = [
        f"Odysseus note: {note.id}",
        f"Type: {note.note_type}",
    ]
    if note.owner:
        parts.append(f"Owner: {note.owner}")
    if note.label:
        parts.append(f"Label: {note.label}")
    if note.content.strip():
        parts.extend(["", note.content.strip()])
    return "\n".join(parts)


def parse_due(raw: str | None) -> datetime | date | None:
    if not raw:
        return None
    try:
        parsed = date_parser.parse(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed.time() == datetime.min.time() and "T" not in raw and ":" not in raw:
        return parsed.date()
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_multistatus(response: str) -> list[RemoteTodo]:
    try:
        root = ET.fromstring(response)
    except ET.ParseError:
        return []
    todos: list[RemoteTodo] = []
    for resp in root.findall(".//{DAV:}response"):
        href = resp.findtext("{DAV:}href", "")
        etag = resp.findtext(".//{DAV:}getetag")
        calendar_data = resp.findtext(".//{urn:ietf:params:xml:ns:caldav}calendar-data", "")
        if not calendar_data:
            continue
        for remote in parse_remote_vtodos(calendar_data, href, etag):
            todos.append(remote)
    return todos


def parse_remote_vtodos(calendar_data: str, href: str, etag: str | None) -> list[RemoteTodo]:
    try:
        cal = Calendar.from_ical(calendar_data)
    except ValueError:
        return []
    todos: list[RemoteTodo] = []
    for component in cal.walk("VTODO"):
        uid = str(component.get("uid", "")).strip()
        if not uid:
            continue
        title = str(component.get("summary", "")).strip() or "CalDAV Aufgabe"
        description = str(component.get("description", "") or "")
        status = str(component.get("status", "NEEDS-ACTION")).upper()
        completed = status == "COMPLETED"
        due = decoded_due(component)
        payload = {
            "title": title,
            "description": description,
            "due": due.isoformat() if due else None,
            "completed": completed,
        }
        todos.append(
            RemoteTodo(
                uid=uid,
                href=href,
                etag=etag,
                title=title,
                description=description,
                due=due,
                completed=completed,
                remote_hash=stable_hash(payload),
            )
        )
    return todos


def decoded_due(component) -> datetime | date | None:
    try:
        value = component.decoded("due")
    except (KeyError, ValueError):
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return value
    return None


def apply_remote_changes(
    conn: sqlite3.Connection,
    config: Config,
    remotes: list[RemoteTodo],
) -> int:
    changed = 0
    for remote in remotes:
        mapping = conn.execute(
            "select * from caldav_todo_sync where uid = ?",
            (remote.uid,),
        ).fetchone()
        if mapping:
            if remote_matches_last_local_push(conn, mapping, remote):
                continue
            changed += apply_remote_to_mapped_note(conn, mapping, remote)
            continue

        parsed = parse_odysseus_uid(remote.uid)
        if parsed:
            note = conn.execute("select * from notes where id = ?", (parsed["note_id"],)).fetchone()
            if note:
                upsert_mapping(
                    conn,
                    uid=remote.uid,
                    note_id=parsed["note_id"],
                    item_key=parsed.get("item_key"),
                    item_index=None,
                    href=remote.href,
                    etag=remote.etag,
                    origin="odysseus",
                    remote_hash=remote.remote_hash,
                )
                mapping = conn.execute(
                    "select * from caldav_todo_sync where uid = ?",
                    (remote.uid,),
                ).fetchone()
                if remote_matches_last_local_push(conn, mapping, remote):
                    continue
                changed += apply_remote_to_mapped_note(conn, mapping, remote)
                continue

        changed += import_remote_as_note(conn, config, remote)
    conn.commit()
    return changed


def remote_matches_last_local_push(
    conn: sqlite3.Connection,
    mapping: sqlite3.Row,
    remote: RemoteTodo,
) -> bool:
    if mapping["origin"] != "odysseus":
        return False
    if mapping["last_local_hash"] != remote.remote_hash:
        return False
    conn.execute(
        """
        update caldav_todo_sync
        set href = ?, etag = ?, last_remote_hash = ?, updated_at = ?
        where uid = ?
        """,
        (remote.href, remote.etag, remote.remote_hash, utc_text(), remote.uid),
    )
    return True


def apply_remote_to_mapped_note(
    conn: sqlite3.Connection,
    mapping: sqlite3.Row,
    remote: RemoteTodo,
) -> int:
    note = conn.execute("select * from notes where id = ?", (mapping["note_id"],)).fetchone()
    if not note:
        return 0

    now = utc_text()
    changed = 0
    items = parse_items(note["items"])
    item_index = resolve_item_index(items, mapping["item_key"], mapping["item_index"])
    due_date = format_due(remote.due)

    if item_index is not None:
        item = items[item_index]
        if item_title(item) != remote.title:
            item["text"] = remote.title
            changed = 1
        if bool(item.get("done")) != remote.completed:
            item["done"] = remote.completed
            item["checked"] = remote.completed
            changed = 1
        updates = ["items = ?", "updated_at = ?"]
        values: list[Any] = [json.dumps(items, ensure_ascii=False), now]
        if due_date is not None and due_date != (note["due_date"] or None):
            updates.insert(1, "due_date = ?")
            values.insert(1, due_date)
        if changed or len(updates) > 2:
            values.append(note["id"])
            conn.execute(f"update notes set {', '.join(updates)} where id = ?", values)
    else:
        updates = []
        values = []
        if (note["title"] or "") != remote.title:
            updates.append("title = ?")
            values.append(remote.title)
        if mapping["origin"] != "odysseus" and (note["content"] or "") != remote.description:
            updates.append("content = ?")
            values.append(remote.description)
        archived = 1 if remote.completed else 0
        if int(note["archived"] or 0) != archived:
            updates.append("archived = ?")
            values.append(archived)
        if due_date is not None and due_date != (note["due_date"] or None):
            updates.append("due_date = ?")
            values.append(due_date)
        if updates:
            updates.append("updated_at = ?")
            values.append(now)
            values.append(note["id"])
            conn.execute(f"update notes set {', '.join(updates)} where id = ?", values)
            changed = 1

    conn.execute(
        """
        update caldav_todo_sync
        set href = ?, etag = ?, last_remote_hash = ?, updated_at = ?
        where uid = ?
        """,
        (remote.href, remote.etag, remote.remote_hash, now, remote.uid),
    )
    return changed


def import_remote_as_note(conn: sqlite3.Connection, config: Config, remote: RemoteTodo) -> int:
    existing_note_id = find_existing_ha_import(conn, config, remote)
    if existing_note_id:
        upsert_mapping(
            conn,
            uid=remote.uid,
            note_id=existing_note_id,
            item_key=None,
            item_index=None,
            href=remote.href,
            etag=remote.etag,
            origin="caldav",
            remote_hash=remote.remote_hash,
        )
        return 0

    note_id = str(uuid.uuid4())
    now = utc_text()
    conn.execute(
        """
        insert into notes (
            id, owner, title, content, items, note_type, color, label, pinned, archived,
            due_date, source, session_id, sort_order, image_url, repeat,
            ai_classification, ai_content_hash, agent_session_id, created_at, updated_at
        ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            note_id,
            config.owner,
            remote.title,
            remote.description,
            None,
            "todo",
            None,
            "CalDAV",
            0,
            1 if remote.completed else 0,
            format_due(remote.due),
            "caldav",
            None,
            0,
            None,
            "none",
            None,
            None,
            None,
            now,
            now,
        ),
    )
    upsert_mapping(
        conn,
        uid=remote.uid,
        note_id=note_id,
        item_key=None,
        item_index=None,
        href=remote.href,
        etag=remote.etag,
        origin="caldav",
        remote_hash=remote.remote_hash,
    )
    return 1


def find_existing_ha_import(
    conn: sqlite3.Connection,
    config: Config,
    remote: RemoteTodo,
) -> str | None:
    if not is_home_assistant_remote(remote):
        return None
    row = conn.execute(
        """
        select id
        from notes
        where owner = ?
          and source = 'caldav'
          and label = 'CalDAV'
          and coalesce(archived, 0) = 0
          and lower(title) = lower(?)
        order by created_at asc, id asc
        limit 1
        """,
        (config.owner, remote.title),
    ).fetchone()
    return str(row["id"]) if row else None


def is_home_assistant_remote(remote: RemoteTodo) -> bool:
    return remote.uid.startswith("ha-") or "Quelle: Home Assistant" in remote.description


def resolve_item_index(
    items: list[dict[str, Any]],
    item_key: str | None,
    item_index: int | None,
) -> int | None:
    if item_key is not None:
        for index, item in enumerate(items):
            if str(item.get("id") or index) == str(item_key):
                return index
    if item_index is not None and 0 <= item_index < len(items):
        return item_index
    return None


def push_local_changes(
    conn: sqlite3.Connection,
    client: CalDAVClient,
    todos: list[LocalTodo],
) -> int:
    pushed = 0
    for todo in todos:
        mapping = conn.execute(
            "select * from caldav_todo_sync where uid = ?",
            (todo.uid,),
        ).fetchone()
        if mapping and mapping["last_local_hash"] == todo.local_hash:
            continue
        client.put_vtodo(todo)
        upsert_mapping(
            conn,
            uid=todo.uid,
            note_id=todo.note_id,
            item_key=todo.item_key,
            item_index=todo.item_index,
            href=object_path(client.config.collection_url, todo.uid),
            etag=None,
            origin=mapping["origin"] if mapping else "odysseus",
            local_hash=todo.local_hash,
        )
        pushed += 1
    conn.commit()
    return pushed


def upsert_mapping(
    conn: sqlite3.Connection,
    *,
    uid: str,
    note_id: str,
    item_key: str | None,
    item_index: int | None,
    href: str | None,
    etag: str | None,
    origin: str,
    local_hash: str | None = None,
    remote_hash: str | None = None,
) -> None:
    now = utc_text()
    conn.execute(
        """
        insert into caldav_todo_sync (
            uid, note_id, item_key, item_index, href, etag,
            last_local_hash, last_remote_hash, origin, created_at, updated_at
        ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        on conflict(uid) do update set
            note_id = excluded.note_id,
            item_key = excluded.item_key,
            item_index = excluded.item_index,
            href = coalesce(excluded.href, caldav_todo_sync.href),
            etag = coalesce(excluded.etag, caldav_todo_sync.etag),
            last_local_hash = coalesce(excluded.last_local_hash, caldav_todo_sync.last_local_hash),
            last_remote_hash = coalesce(
                excluded.last_remote_hash,
                caldav_todo_sync.last_remote_hash
            ),
            origin = excluded.origin,
            updated_at = excluded.updated_at
        """,
        (
            uid,
            note_id,
            item_key,
            item_index,
            href,
            etag,
            local_hash,
            remote_hash,
            origin,
            now,
            now,
        ),
    )


def local_todo_to_ical(todo: LocalTodo) -> str:
    cal = Calendar()
    cal.add("prodid", "-//Odysseus CalDAV Todos//DE")
    cal.add("version", "2.0")
    component = Todo()
    component.add("uid", todo.uid)
    component.add("dtstamp", datetime.now(UTC))
    component.add("summary", todo.title)
    component.add("description", todo.description)
    component.add("status", "COMPLETED" if todo.completed else "NEEDS-ACTION")
    component.add("x-odysseus-note-id", todo.note_id)
    if todo.item_key is not None:
        component.add("x-odysseus-item-key", todo.item_key)
    if todo.due:
        component.add("due", todo.due)
    if todo.completed:
        component.add("completed", datetime.now(UTC))
        component.add("percent-complete", 100)
    cal.add_component(component)
    return cal.to_ical().decode("utf-8")


def object_url(collection_url: str, uid: str) -> str:
    return collection_url.rstrip("/") + "/" + parse.quote(uid, safe="") + ".ics"


def object_path(collection_url: str, uid: str) -> str:
    parsed = parse.urlparse(object_url(collection_url, uid))
    return parsed.path


def parse_odysseus_uid(uid: str) -> dict[str, str] | None:
    item_match = re.match(r"^odysseus-note-(?P<note_id>.+)-item-(?P<item_key>.+)@odysseus$", uid)
    if item_match:
        return item_match.groupdict()
    note_match = re.match(r"^odysseus-note-(?P<note_id>.+)@odysseus$", uid)
    if note_match:
        return note_match.groupdict()
    return None


def safe_uid_part(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_.-]+", "-", value).strip("-")
    return cleaned or stable_item_key(value)


def stable_item_key(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def stable_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def format_due(value: datetime | date | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def utc_text() -> str:
    return datetime.now(UTC).replace(tzinfo=None).isoformat(sep=" ")


def sync_once(config: Config) -> dict[str, int]:
    client = CalDAVClient(config)
    client.ensure_collection()
    with db_connect(config) as conn:
        remote_todos = client.list_vtodos()
        remote_changed = apply_remote_changes(conn, config, remote_todos)
        notes = load_notes(conn, config)
        uid_overrides = load_note_uid_overrides(conn)
        local_todos = local_todos_for_notes(notes, uid_overrides)
        pushed = push_local_changes(conn, client, local_todos)
        return {
            "remote_seen": len(remote_todos),
            "remote_applied": remote_changed,
            "notes_seen": len(notes),
            "local_todos": len(local_todos),
            "pushed": pushed,
        }


def main() -> None:
    config = Config.from_env()
    logger.info(
        "Starting Odysseus CalDAV todo sync collection=%s owners=%s interval=%ss",
        html.escape(config.collection_url),
        ",".join(config.sync_owners),
        config.interval_seconds,
    )
    while True:
        try:
            result = sync_once(config)
            logger.info("Sync completed: %s", result)
        except Exception:
            logger.exception("Sync failed")
        time.sleep(config.interval_seconds)


if __name__ == "__main__":
    main()
