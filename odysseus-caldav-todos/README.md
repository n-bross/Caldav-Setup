# Odysseus CalDAV Todos

Small sidecar service that syncs Odysseus notes/todos with a CalDAV VTODO
collection.

It does not fork or patch Odysseus. The service mounts Odysseus' persistent
SQLite database, reads/writes the `notes` table, and stores its own UID mapping
in `caldav_todo_sync`.

## Mapping

- Odysseus `todo`, `task` and `checklist` notes become VTODOs.
- A checklist note with items becomes one VTODO per item.
- A plain todo/task note becomes one VTODO.
- Completed remote VTODOs mark checklist items as done. For plain notes they
  archive the note in Odysseus.
- Remote VTODOs not created by Odysseus are imported as Odysseus todo notes.

## Environment

```env
ODYSSEUS_DB_PATH=/odysseus-data/app.db
ODYSSEUS_OWNER=nbross
ODYSSEUS_SYNC_OWNERS=nbross,api
ODYSSEUS_NOTE_TYPES=todo,task,checklist
CALDAV_COLLECTION_URL=https://tasks.nbross.cloud/caldav/tasks/odysseus/
CALDAV_USERNAME=tasks
CALDAV_PASSWORD=...
SYNC_INTERVAL_SECONDS=60
```

`ODYSSEUS_OWNER` is used for VTODOs imported from CalDAV. `ODYSSEUS_SYNC_OWNERS`
controls which existing Odysseus notes are exported.
