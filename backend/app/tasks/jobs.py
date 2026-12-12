"""Background jobs."""

from __future__ import annotations

import asyncio

from app.core.database import AsyncSessionLocal
from app.core.logging import get_logger
from app.database_sync import DatabaseSyncService
from app.services.subscription_service import SubscriptionService
from app.automation.media_handler import MediaHandler
from app.tasks.celery_app import celery_app

logger = get_logger(__name__)


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


@celery_app.task(name="app.tasks.jobs.run_encrypted_backup")
def run_encrypted_backup():
    async def _inner():
        async with AsyncSessionLocal() as session:
            sync = DatabaseSyncService()
            sha = await sync.sync_now(session, reason="scheduled_12h")
            await session.commit()
            return sha

    try:
        sha = _run(_inner())
        logger.info("backup_ok", commit=sha[:12] if sha else None)
        return {"ok": True, "sha": sha}
    except Exception as e:
        logger.error("backup_failed", error=str(e))
        return {"ok": False, "error": str(e)}


@celery_app.task(name="app.tasks.jobs.expire_subscriptions")
def expire_subscriptions():
    async def _inner():
        async with AsyncSessionLocal() as session:
            svc = SubscriptionService()
            n = await svc.expire_due_subscriptions(session)
            await session.commit()
            return n

    n = _run(_inner())
    return {"expired": n}


@celery_app.task(name="app.tasks.jobs.cleanup_temp_media")
def cleanup_temp_media():
    handler = MediaHandler()
    removed = handler.cleanup_stale()
    return {"removed_dirs": removed}


@celery_app.task(name="app.tasks.jobs.scheduled_github_sync")
def scheduled_github_sync():
    return run_encrypted_backup()


@celery_app.task(name="app.tasks.jobs.run_automation_batch")
def run_automation_batch(
    source_channel_id: int,
    processing_channel_id: int,
    storage_channel_id: int,
    final_channel_id: int,
    limit: int = 20,
):
    from app.automation.pipeline import AutomationPipeline

    async def _inner():
        async with AsyncSessionLocal() as session:
            pipeline = AutomationPipeline()
            result = await pipeline.run_batch(
                session,
                source_channel_id,
                processing_channel_id,
                storage_channel_id,
                final_channel_id,
                limit=limit,
            )
            await session.commit()
            return result

    return _run(_inner())
