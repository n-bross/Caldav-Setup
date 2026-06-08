import asyncio
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.config import get_settings
from todo_kalender.database import get_db
from todo_kalender.models import (
    FocusBlock,
    FocusBlockStatus,
    PromptChannel,
    PromptEvent,
    Task,
    TaskStatus,
    TimeEntry,
    TimeEntrySource,
)
from todo_kalender.schemas import HomeAssistantWebhook, TaskResponse, TimerResponse
from todo_kalender.services.caldav import create_home_assistant_caldav_todo
from todo_kalender.services.defaults import get_or_create_inbox
from todo_kalender.services.timers import get_running_timer, start_timer, stop_timer

router = APIRouter(prefix="/api/ha", tags=["home-assistant"])


def short_button_title(index: int, title: str, max_length: int = 26) -> str:
    prefix = f"{index} "
    available = max_length - len(prefix)
    if len(title) <= available:
        return f"{prefix}{title}"
    return f"{prefix}{title[: max(1, available - 1)].rstrip()}."


def verify_ha_secret(
    secret: str | None = Query(default=None),
    x_todo_kalender_secret: str | None = Header(default=None),
) -> None:
    expected = get_settings().home_assistant_webhook_secret
    if not expected:
        return
    if secret == expected or x_todo_kalender_secret == expected:
        return
    raise HTTPException(401, "Invalid Home Assistant webhook secret")


@router.get("/suggestions")
async def home_assistant_suggestions(
    _: None = Depends(verify_ha_secret),
    db: AsyncSession = Depends(get_db),
    limit: int = Query(default=2, ge=1, le=3),
):
    result = await db.execute(
        select(Task)
        .where(Task.status.in_([TaskStatus.in_progress, TaskStatus.open]))
        .order_by(
            (Task.status == TaskStatus.in_progress).desc(),
            Task.due_at.is_(None),
            Task.due_at,
            Task.priority.desc(),
            Task.updated_at.desc(),
        )
        .limit(limit)
    )
    tasks = result.scalars().all()

    response: dict[str, str | int | None] = {
        "title": "Was passt jetzt?",
        "summary": f"{len(tasks)} Vorschlaege",
        "message": "Keine offene Aufgabe gefunden. Diktier kurz, was dir im Kopf liegt.",
        "task_count": len(tasks),
    }

    if tasks:
        lines = [f"{index}. {task.title}" for index, task in enumerate(tasks, start=1)]
        response["message"] = "\n".join(lines)

    for index in range(1, 4):
        task = tasks[index - 1] if len(tasks) >= index else None
        response[f"task_{index}_id"] = task.id if task else ""
        response[f"task_{index}_title"] = task.title if task else ""
        response[f"task_{index}_button"] = short_button_title(index, task.title) if task else ""

    return response


@router.post("/webhook/{event_type}")
async def home_assistant_webhook(
    event_type: str,
    payload: HomeAssistantWebhook,
    _: None = Depends(verify_ha_secret),
    db: AsyncSession = Depends(get_db),
):
    prompt_event = PromptEvent(
        type=event_type,
        channel=PromptChannel.home_assistant,
        responded_at=datetime.now(UTC),
        payload=payload.model_dump(mode="json"),
    )
    db.add(prompt_event)

    action = payload.action.lower().strip()

    if action in {"capture", "capture_start", "new_task", "new_task_start", "task"}:
        if not payload.text:
            raise HTTPException(400, "text is required for capture")
        settings = get_settings()
        if settings.home_assistant_capture_target == "odysseus_caldav":
            caldav_todo = await asyncio.to_thread(
                create_home_assistant_caldav_todo,
                title=payload.text,
                event_type=event_type,
                action=action,
                start_requested=action in {"capture_start", "new_task_start"},
                notes=payload.text,
            )

            if action in {"capture_start", "new_task_start"}:
                inbox = await get_or_create_inbox(db)
                task = Task(
                    list_id=inbox.id,
                    title=payload.text,
                    source="home_assistant_timer",
                )
                db.add(task)
                await db.flush()
                timer = await start_timer(db, task_id=task.id)
                await db.commit()
                await db.refresh(task)
                await db.refresh(timer)
                return {
                    "ok": True,
                    "action": action,
                    "target": "odysseus_caldav",
                    "caldav": caldav_todo,
                    "task": TaskResponse.model_validate(task),
                    "timer": TimerResponse.model_validate(timer),
                }

            await db.commit()
            return {
                "ok": True,
                "action": action,
                "target": "odysseus_caldav",
                "caldav": caldav_todo,
            }

        inbox = await get_or_create_inbox(db)
        task = Task(
            list_id=inbox.id,
            title=payload.text,
            source="home_assistant",
        )
        db.add(task)
        await db.flush()

        if action in {"capture_start", "new_task_start"}:
            timer = await start_timer(db, task_id=task.id)
            await db.commit()
            await db.refresh(task)
            await db.refresh(timer)
            return {
                "ok": True,
                "action": action,
                "task": TaskResponse.model_validate(task),
                "timer": TimerResponse.model_validate(timer),
            }

        await db.commit()
        await db.refresh(task)
        return {"ok": True, "action": action, "task": TaskResponse.model_validate(task)}

    if action in {"start", "start_timer"}:
        timer = await start_timer(
            db,
            task_id=payload.task_id,
            focus_block_id=payload.focus_block_id,
        )
        await db.commit()
        await db.refresh(timer)
        return {"ok": True, "action": action, "timer": TimerResponse.model_validate(timer)}

    if action in {"stop", "stop_timer"}:
        timer = await stop_timer(db, note=payload.text, energy_after=payload.energy_after)
        await db.commit()
        await db.refresh(timer)
        return {"ok": True, "action": action, "timer": TimerResponse.model_validate(timer)}

    if action == "pause":
        timer = await get_running_timer(db)
        if timer:
            timer = await stop_timer(db, note=payload.text or "Pause via Home Assistant")
            await db.commit()
            await db.refresh(timer)
            return {"ok": True, "action": action, "timer": TimerResponse.model_validate(timer)}
        await db.commit()
        return {"ok": True, "action": action, "running_timer": False}

    if action in {"stop_done", "finish", "finish_task", "complete_current"}:
        timer = await get_running_timer(db)
        task_id = payload.task_id
        if timer:
            task_id = task_id or timer.task_id
            timer = await stop_timer(db, note=payload.text or "Fertig via Home Assistant")

        task = await db.get(Task, task_id) if task_id else None
        if task:
            task.status = TaskStatus.done
            task.updated_at = datetime.now(UTC)

        await db.commit()
        if timer:
            await db.refresh(timer)
        if task:
            await db.refresh(task)
        return {
            "ok": True,
            "action": action,
            "running_timer": bool(timer),
            "timer": TimerResponse.model_validate(timer) if timer else None,
            "task": TaskResponse.model_validate(task) if task else None,
        }

    if action in {"snooze", "later"}:
        minutes = payload.snooze_minutes or payload.duration_minutes or 15
        if payload.focus_block_id:
            block = await db.get(FocusBlock, payload.focus_block_id)
            if not block:
                raise HTTPException(404, "Focus block not found")
            delta = timedelta(minutes=minutes)
            block.planned_start += delta
            block.planned_end += delta
            block.updated_at = datetime.now(UTC)
            await db.commit()
            await db.refresh(block)
            return {
                "ok": True,
                "action": action,
                "snooze_minutes": minutes,
                "focus_block_id": block.id,
            }
        await db.commit()
        return {"ok": True, "action": action, "snooze_minutes": minutes}

    if action == "skip":
        if not payload.focus_block_id:
            raise HTTPException(400, "focus_block_id is required")
        block = await db.get(FocusBlock, payload.focus_block_id)
        if not block:
            raise HTTPException(404, "Focus block not found")
        block.status = FocusBlockStatus.skipped
        block.updated_at = datetime.now(UTC)
        await db.commit()
        return {"ok": True, "action": action, "focus_block_id": block.id}

    if action in {"done", "complete", "complete_task"}:
        if not payload.task_id:
            raise HTTPException(400, "task_id is required")
        task = await db.get(Task, payload.task_id)
        if not task:
            raise HTTPException(404, "Task not found")
        task.status = TaskStatus.done
        task.updated_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(task)
        return {"ok": True, "action": action, "task": TaskResponse.model_validate(task)}

    if action in {"log", "log_time"}:
        if not payload.duration_minutes:
            raise HTTPException(400, "duration_minutes is required")
        entry = TimeEntry(
            task_id=payload.task_id,
            focus_block_id=payload.focus_block_id,
            duration_minutes=payload.duration_minutes,
            source=TimeEntrySource.ha,
            energy_before=payload.energy_before,
            energy_after=payload.energy_after,
            note=payload.text,
        )
        db.add(entry)
        await db.commit()
        await db.refresh(entry)
        return {"ok": True, "action": action, "time_entry_id": entry.id}

    await db.commit()
    return {"ok": True, "action": action, "logged_only": True}
