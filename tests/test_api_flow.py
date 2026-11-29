from datetime import UTC, datetime, timedelta

HA_HEADERS = {"X-Todo-Kalender-Secret": "test-secret"}


def test_core_flow(client):
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    space_response = client.post(
        "/api/spaces",
        json={"name": "Privat", "slug": "privat", "color": "#7B68EE"},
    )
    assert space_response.status_code == 201
    space = space_response.json()
    assert space["event_collection_path"] == "/tasks/privat/"

    lists_response = client.get("/api/task-lists")
    assert lists_response.status_code == 200
    lists = lists_response.json()
    default_list = next(item for item in lists if item["space_id"] == space["id"])
    assert default_list["caldav_collection_path"] == "/tasks/privat-tasks/"

    standalone_response = client.post(
        "/api/task-lists",
        json={"name": "Einkaufen", "slug": "einkaufen"},
    )
    assert standalone_response.status_code == 201
    assert standalone_response.json()["caldav_collection_path"] == "/tasks/einkaufen/"

    task_response = client.post(
        "/api/tasks",
        json={
            "list_id": default_list["id"],
            "title": "Wohnung aufraeumen",
            "estimate_minutes": 20,
            "first_step": "Muellsack holen",
            "energy_required": 2,
        },
    )
    assert task_response.status_code == 201
    task = task_response.json()
    assert task["status"] == "open"

    start = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=5)
    end = start + timedelta(minutes=30)
    block_response = client.post(
        "/api/focus-blocks",
        json={
            "task_id": task["id"],
            "planned_start": start.isoformat(),
            "planned_end": end.isoformat(),
        },
    )
    assert block_response.status_code == 201
    block = block_response.json()
    assert block["space_id"] == space["id"]

    timer_response = client.post(
        "/api/timer/start",
        json={"task_id": task["id"], "focus_block_id": block["id"]},
    )
    assert timer_response.status_code == 200
    assert timer_response.json()["task_id"] == task["id"]

    stopped_response = client.post(
        "/api/timer/stop",
        json={"note": "Erster Block", "energy_after": 3},
    )
    assert stopped_response.status_code == 200
    assert stopped_response.json()["duration_minutes"] >= 1

    today_response = client.get("/api/today")
    assert today_response.status_code == 200
    today = today_response.json()
    assert today["today_minutes"] >= 1

    suggestions_response = client.get("/api/ha/suggestions", headers=HA_HEADERS)
    assert suggestions_response.status_code == 200
    suggestions = suggestions_response.json()
    assert suggestions["task_count"] >= 1
    assert "Wohnung aufraeumen" in suggestions["message"]

    blocked_suggestions = client.get(
        "/api/ha/suggestions", headers={"X-Todo-Kalender-Secret": "wrong"}
    )
    assert blocked_suggestions.status_code == 401

    sync_response = client.post("/api/sync/caldav?dry_run=true")
    assert sync_response.status_code == 200
    sync = sync_response.json()
    assert sync["dry_run"] is True
    assert sync["collections_checked"] == 4
    assert sync["tasks_pushed"] == 1
    assert sync["focus_blocks_pushed"] == 1
    assert sync["time_entries_pushed"] == 1

    ha_capture = client.post(
        "/api/ha/webhook/morning",
        headers=HA_HEADERS,
        json={"action": "capture", "text": "Neue Idee einsortieren"},
    )
    assert ha_capture.status_code == 200
    assert ha_capture.json()["task"]["title"] == "Neue Idee einsortieren"

    ha_capture_start = client.post(
        "/api/ha/webhook/capture",
        headers=HA_HEADERS,
        json={"action": "capture_start", "text": "Direkt anfangen"},
    )
    assert ha_capture_start.status_code == 200
    started_task = ha_capture_start.json()["task"]
    assert started_task["title"] == "Direkt anfangen"
    assert started_task["status"] == "in_progress"

    ha_stop_done = client.post(
        "/api/ha/webhook/focus",
        headers=HA_HEADERS,
        json={"action": "stop_done", "task_id": started_task["id"]},
    )
    assert ha_stop_done.status_code == 200
    assert ha_stop_done.json()["task"]["status"] == "done"
