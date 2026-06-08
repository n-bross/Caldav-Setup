# Todo-Kalender

ADHD-friendly calendar and task orchestration for Apple/Fantastical, Home Assistant prompts,
time tracking and AI/MCP access.

This is the new clean build. It starts with the API and database core:

- Spaces create event calendars and default task lists.
- Standalone task lists are first-class.
- Tasks support estimates, first steps, energy, due dates and recurrence.
- Focus blocks represent planned time.
- Timer sessions create actual time entries.
- Home Assistant webhooks can drive prompts and quick actions.

## Local Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn todo_kalender.main:app --reload
```

The default database is local SQLite at `todo_kalender.db`.

For Postgres/Radicale, use Docker Compose once the `.env` file is configured.

## Useful Endpoints

- `GET /health`
- `GET /api/today`
- `POST /api/spaces`
- `POST /api/task-lists`
- `POST /api/tasks`
- `POST /api/focus-blocks`
- `POST /api/timer/start`
- `POST /api/timer/stop`
- `POST /api/ha/webhook/{event_type}`
- `POST /api/sync/caldav`
- `POST /api/sync/odysseus`

## CalDAV Sync

Dry-run without Radicale:

```bash
curl -s -X POST "http://127.0.0.1:8100/api/sync/caldav?dry_run=true"
```

Real sync against the configured Radicale server:

```bash
curl -s -X POST "http://127.0.0.1:8100/api/sync/caldav"
```

Or via CLI:

```bash
python scripts/sync_caldav.py
```

In Docker Compose, the `sync` service runs the same sync loop continuously.
Configure the interval with `TODO_KALENDER_CALDAV_SYNC_INTERVAL_SECONDS`.

The sync currently does:

- creates CalDAV collections for spaces, task lists and `Zeitlog`
- pushes tasks as VTODOs
- pulls VTODO changes from native apps back into the DB
- pushes planned focus blocks as VEVENTs
- pulls edits to known focus block VEVENTs back into the DB
- pushes actual timer entries with start/end as VEVENTs into `Zeitlog`
- imports shortcut-created VTODOs with `X-TODO-KALENDER-START:TRUE` and starts a timer

## iOS Shortcuts

Shortcuts can write VTODO files directly to Radicale. Use
`X-TODO-KALENDER-START:TRUE` when the imported task should immediately start a
timer. See [docs/ios-shortcut-caldav.md](docs/ios-shortcut-caldav.md).

## Home Assistant

Copy [home-assistant/packages/todo_kalender.yaml](home-assistant/packages/todo_kalender.yaml)
into your Home Assistant `packages/` directory.

Then edit:

- `notify.mobile_app_REPLACE_ME` to your phone notify service
- `input_text.todo_kalender_api_url`
- `input_text.todo_kalender_webhook_secret`

The package sends morning, midday and evening prompts and forwards button/text replies to
`/api/ha/webhook/{event_type}`.

Set `TODO_KALENDER_HOME_ASSISTANT_CAPTURE_TARGET=odysseus_caldav` when Home Assistant
captures should land in the Odysseus CalDAV todo collection instead of the local
Todo-Kalender inbox.

## Operations

- Deploy to the VPS without overwriting secrets: `scripts/deploy_vps.sh`
- Create a VPS backup: `scripts/backup_vps_data.sh`
