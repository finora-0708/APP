"""Celery application and periodic tasks."""

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "telegram_automation",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=[
        "app.tasks.jobs",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    worker_prefetch_multiplier=1,
)

celery_app.conf.beat_schedule = {
    "encrypted-backup-every-12h": {
        "task": "app.tasks.jobs.run_encrypted_backup",
        "schedule": crontab(minute=0, hour=f"*/{settings.backup_interval_hours}"),
    },
    "expire-subscriptions": {
        "task": "app.tasks.jobs.expire_subscriptions",
        "schedule": crontab(minute="*/15"),
    },
    "cleanup-temp-media": {
        "task": "app.tasks.jobs.cleanup_temp_media",
        "schedule": crontab(minute="*/30"),
    },
    "github-sync-interval": {
        "task": "app.tasks.jobs.scheduled_github_sync",
        "schedule": crontab(minute=f"*/{max(1, settings.github_sync_interval_minutes)}"),
    },
}
