from fastapi import APIRouter

from app.core.config import get_settings
from app.database_sync import DatabaseSyncService

router = APIRouter()


@router.get("/health")
async def api_health():
    settings = get_settings()
    sync = DatabaseSyncService()
    return {
        "status": "ok",
        "env": settings.app_env,
        "github_sync": sync.get_status(),
    }
