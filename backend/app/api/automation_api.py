"""Automation control API + channel selection from connected account."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.logging import get_logger
from app.models.channel import TelegramChannel
from app.telegram import TelegramClientManager

logger = get_logger(__name__)
router = APIRouter()
_client_manager = None

def _cm():
    global _client_manager
    if _client_manager is None:
        _client_manager = TelegramClientManager()
    return _client_manager


class RunBatchBody(BaseModel):
    source_channel_id: int | None = None
    processing_channel_id: int | None = None
    final_channel_id: int | None = None
    limit: int = 20


class ChannelSelectBody(BaseModel):
    source_channel_id: int = Field(..., description="Telegram channel/group id for source")
    processing_channel_id: int = Field(..., description="Processing channel id")
    final_channel_id: int = Field(..., description="Final media channel id")
    source_title: str | None = None
    processing_title: str | None = None
    final_title: str | None = None
    source_username: str | None = None
    processing_username: str | None = None
    final_username: str | None = None


@router.post("/run-batch")
async def run_batch(body: RunBatchBody, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    # Prefer DB-configured channels
    src, proc, fin = body.source_channel_id, body.processing_channel_id, body.final_channel_id
    if not all([src, proc, fin]):
        result = await db.execute(select(TelegramChannel).where(TelegramChannel.is_active == True))  # noqa: E712
        by_type = {c.channel_type: c for c in result.scalars().all()}
        src = src or (by_type.get("source").telegram_id if by_type.get("source") else settings.source_channel_id)
        proc = proc or (
            by_type.get("processing").telegram_id if by_type.get("processing") else settings.processing_channel_id
        )
        fin = fin or (by_type.get("final").telegram_id if by_type.get("final") else settings.final_channel_id)

    if not all([src, proc, fin]):
        raise HTTPException(400, "Select Source, Processing and Final channels first")

    try:
        from app.tasks.jobs import run_automation_batch

        task = run_automation_batch.delay(int(src), int(proc), int(fin), body.limit)
        return {"task_id": task.id, "status": "queued"}
    except Exception as e:
        # Celery/Redis may not be up – run inline fallback note
        raise HTTPException(503, f"Worker unavailable: {e}")


@router.get("/channels")
async def get_configured_channels(db: AsyncSession = Depends(get_db)):
    """Currently saved Source / Processing / Final channels."""
    result = await db.execute(select(TelegramChannel))
    rows = list(result.scalars().all())
    out: Dict[str, Any] = {"source": None, "processing": None, "final": None}
    for c in rows:
        out[c.channel_type] = {
            "telegram_id": c.telegram_id,
            "title": c.title,
            "username": c.username,
            "is_active": c.is_active,
        }
    return out


@router.get("/dialogs")
async def list_account_dialogs(db: AsyncSession = Depends(get_db)):
    """
    List channels / supergroups / groups visible to the connected Telethon user account.
    Used in admin UI to pick Source, Processing, Final channels.
    """
    try:
        client = await _cm().ensure_connected(db)
    except Exception as e:
        raise HTTPException(
            400,
            f"Telegram account not connected. Connect it first on Telegram Account page. ({e})",
        )

    dialogs: List[Dict[str, Any]] = []
    try:
        async for d in client.iter_dialogs():
            entity = d.entity
            # channels, supergroups, groups
            is_channel = getattr(entity, "broadcast", False) or getattr(entity, "megagroup", False)
            is_group = d.is_group
            if not (d.is_channel or is_group or is_channel):
                continue
            dialogs.append(
                {
                    "id": d.id,
                    "title": d.title or getattr(entity, "title", None) or str(d.id),
                    "username": getattr(entity, "username", None),
                    "is_channel": bool(d.is_channel or is_channel),
                    "is_group": bool(is_group),
                    "is_megagroup": bool(getattr(entity, "megagroup", False)),
                    "participants_count": getattr(entity, "participants_count", None),
                }
            )
    except Exception as e:
        logger.error("list_dialogs_failed", error=str(e))
        raise HTTPException(500, f"Failed to list dialogs: {e}")

    # Sort by title
    dialogs.sort(key=lambda x: (x.get("title") or "").lower())
    return {"count": len(dialogs), "dialogs": dialogs}


@router.post("/channels")
async def save_channels(body: ChannelSelectBody, db: AsyncSession = Depends(get_db)):
    """Save Source / Processing / Final channel selection into DB."""
    mapping = [
        ("source", body.source_channel_id, body.source_title, body.source_username),
        ("processing", body.processing_channel_id, body.processing_title, body.processing_username),
        ("final", body.final_channel_id, body.final_title, body.final_username),
    ]

    for channel_type, tid, title, username in mapping:
        result = await db.execute(
            select(TelegramChannel).where(TelegramChannel.channel_type == channel_type)
        )
        row = result.scalar_one_or_none()
        if row is None:
            row = TelegramChannel(channel_type=channel_type, telegram_id=tid)
            db.add(row)
        row.telegram_id = tid
        row.title = title
        row.username = username
        row.is_active = True

    await db.flush()
    return {
        "ok": True,
        "source": body.source_channel_id,
        "processing": body.processing_channel_id,
        "final": body.final_channel_id,
    }
