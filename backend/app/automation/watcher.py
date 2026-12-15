"""Auto mode: keep processing until the last post, then wait for new posts and start again."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Optional

from sqlalchemy import select

from app.automation import progress
from app.automation.pipeline import AutomationPipeline
from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.logging import get_logger
from app.models.automation import AutomationSettings
from app.models.channel import TelegramChannel

logger = get_logger(__name__)

POLL_SECONDS = 30
FLAG_KEY = "watch_enabled"

state: Dict[str, Any] = {
    "enabled": False,
    "phase": "stopped",  # stopped | working | waiting | error
    "last_check": None,
    "last_error": None,
    "processed_total": 0,
    "failed_total": 0,
}
_task: Optional[asyncio.Task] = None


async def _save_flag(value: bool) -> None:
    async with AsyncSessionLocal() as s:
        row = (await s.execute(select(AutomationSettings).where(AutomationSettings.key == FLAG_KEY))).scalar_one_or_none()
        if row is None:
            row = AutomationSettings(key=FLAG_KEY, value_type="bool")
            s.add(row)
        row.value = "1" if value else "0"
        await s.commit()


async def flag_enabled() -> bool:
    async with AsyncSessionLocal() as s:
        row = (await s.execute(select(AutomationSettings).where(AutomationSettings.key == FLAG_KEY))).scalar_one_or_none()
        return True if row is None else row.value == "1"  # default ON


async def _channels() -> Dict[str, Any]:
    """Single channels by type; "sources" is the list of ALL source channels."""
    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(select(TelegramChannel).where(TelegramChannel.is_active == True).order_by(TelegramChannel.id))  # noqa: E712
        ).scalars().all()
    out: Dict[str, Any] = {c.channel_type: c.telegram_id for c in rows if c.channel_type != "source"}
    out["sources"] = [c.telegram_id for c in rows if c.channel_type == "source"]
    return out


async def _loop() -> None:
    pipeline = AutomationPipeline()
    first = True
    while state["enabled"]:
        try:
            ch = await _channels()
            if not ch["sources"] or not all(k in ch for k in ("processing", "storage", "final")):
                state.update(phase="error", last_error="Select and save all 4 channels first")
                await asyncio.sleep(POLL_SECONDS)
                continue
            state.update(phase="working", last_error=None)
            res = {"processed": 0, "success": 0, "failed": 0}
            for n, src in enumerate(ch["sources"]):
                async with AsyncSessionLocal() as session:
                    one = await pipeline.run_batch(
                        session, src, ch["processing"], ch["storage"], ch["final"],
                        limit=None, only_new=True, make_admin=first and n == 0, reset=first and n == 0,
                    )
                    await session.commit()
                for k in res:
                    res[k] += one[k]
            first = False
            state["processed_total"] += res["processed"]
            state["failed_total"] += res["failed"]
            state.update(phase="waiting", last_check=time.time())
            if res["processed"] and get_settings().github_token:
                try:
                    from app.database_sync import DatabaseSyncService

                    async with AsyncSessionLocal() as session:
                        await DatabaseSyncService().sync_now(session, reason="watch_batch_done")
                        await session.commit()
                except Exception as exc:  # noqa: BLE001
                    logger.error("watch_github_sync_failed", error=str(exc))
            progress.update(stage="waiting_new_posts")
            await asyncio.sleep(3 if res["processed"] else POLL_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error("watch_loop_error", error=str(exc))
            state.update(phase="error", last_error=str(exc)[:300])
            await asyncio.sleep(60)
    state["phase"] = "stopped"


async def start(persist: bool = True) -> None:
    global _task
    if _task and not _task.done():
        return
    state.update(enabled=True, phase="working", last_error=None)
    if persist:
        await _save_flag(True)
    _task = asyncio.create_task(_loop())


async def stop() -> None:
    global _task
    state.update(enabled=False, phase="stopped")
    await _save_flag(False)
    if _task and not _task.done():
        _task.cancel()
    _task = None


def is_running() -> bool:
    return bool(_task and not _task.done())
