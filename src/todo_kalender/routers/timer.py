from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from todo_kalender.database import get_db
from todo_kalender.schemas import TimerResponse, TimerStart, TimerStop
from todo_kalender.services.timers import get_running_timer, start_timer, stop_timer

router = APIRouter(prefix="/api/timer", tags=["timer"])


@router.post("/start", response_model=TimerResponse)
async def start_timer_endpoint(payload: TimerStart, db: AsyncSession = Depends(get_db)):
    timer = await start_timer(
        db,
        task_id=payload.task_id,
        focus_block_id=payload.focus_block_id,
    )
    await db.commit()
    await db.refresh(timer)
    return timer


@router.post("/stop", response_model=TimerResponse)
async def stop_timer_endpoint(payload: TimerStop | None = None, db: AsyncSession = Depends(get_db)):
    payload = payload or TimerStop()
    timer = await stop_timer(db, note=payload.note, energy_after=payload.energy_after)
    await db.commit()
    await db.refresh(timer)
    return timer


@router.get("/current", response_model=TimerResponse | None)
async def current_timer(db: AsyncSession = Depends(get_db)):
    return await get_running_timer(db)

