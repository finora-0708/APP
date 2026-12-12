"""Automation control API."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.config import get_settings
from app.tasks.jobs import run_automation_batch

router = APIRouter()
settings = get_settings()


class RunBatchBody(BaseModel):
    source_channel_id: int | None = None
    processing_channel_id: int | None = None
    final_channel_id: int | None = None
    limit: int = 20


@router.post("/run-batch")
async def run_batch(body: RunBatchBody, db: AsyncSession = Depends(get_db)):
    src = body.source_channel_id or settings.source_channel_id
    proc = body.processing_channel_id or settings.processing_channel_id
    fin = body.final_channel_id or settings.final_channel_id
    if not all([src, proc, fin]):
        raise HTTPException(400, "Channel IDs required (body or env)")
    # Dispatch to Celery
    task = run_automation_batch.delay(src, proc, fin, body.limit)
    return {"task_id": task.id, "status": "queued"}


@router.get("/channels")
async def get_channels():
    return {
        "source": settings.source_channel_id,
        "processing": settings.processing_channel_id,
        "final": settings.final_channel_id,
    }
