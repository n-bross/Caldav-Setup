# iOS Shortcut via CalDAV

Der Shortcut kann direkt nach Radicale schreiben. Die API importiert die VTODO beim
naechsten automatischen Sync.

## CalDAV-Ziel

- Methode: `PUT`
- URL: `https://tasks.nbross.cloud/caldav/tasks/inbox/<uid>.ics`
- Auth: Basic Auth mit `TODO_KALENDER_CALDAV_USER` und `TODO_KALENDER_CALDAV_PASSWORD`
- Header: `Content-Type: text/calendar; charset=utf-8`

`<uid>` sollte pro Aufgabe eindeutig sein, z. B. `shortcut-<UUID>@todo-kalender`.

## Nur Speichern

```ics
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Todo-Kalender Shortcut//DE
BEGIN:VTODO
UID:shortcut-<UUID>@todo-kalender
DTSTAMP:<YYYYMMDDTHHMMSSZ>
SUMMARY:<Aufgabentitel>
STATUS:NEEDS-ACTION
END:VTODO
END:VCALENDAR
```

## Speichern Und Direkt Starten

```ics
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Todo-Kalender Shortcut//DE
BEGIN:VTODO
UID:shortcut-<UUID>@todo-kalender
DTSTAMP:<YYYYMMDDTHHMMSSZ>
SUMMARY:<Aufgabentitel>
STATUS:NEEDS-ACTION
X-TODO-KALENDER-START:TRUE
END:VTODO
END:VCALENDAR
```

Beim Import wird daraus eine Task. Mit `X-TODO-KALENDER-START:TRUE` startet die API
zusaetzlich sofort den Timer. Der Auto-Sync schreibt die Aufgabe anschliessend ohne
das Start-Flag zurueck, damit sie nicht erneut gestartet wird.
