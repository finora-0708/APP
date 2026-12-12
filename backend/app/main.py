"""FastAPI application entrypoint."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.database import init_db
from app.core.logging import get_logger, setup_logging

settings = get_settings()
setup_logging(debug=settings.app_debug)
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("starting_application", env=settings.app_env)
    await init_db()
    # Seed default plans if empty
    from app.core.database import AsyncSessionLocal
    from app.services.subscription_service import SubscriptionService
    async with AsyncSessionLocal() as session:
        await SubscriptionService().seed_default_plans(session)
        await session.commit()
    # Ensure temp media dir exists
    import os
    os.makedirs(settings.temp_media_dir, exist_ok=True)
    delivery_app = None
    try:
        from app.telegram.delivery_bot import start_in_background

        delivery_app = await start_in_background()
    except Exception as exc:  # noqa: BLE001
        logger.error("delivery_bot_start_failed", error=str(exc))
    try:
        from app.automation import watcher

        if await watcher.flag_enabled():
            await watcher.start(persist=False)  # auto mode survives redeploys
    except Exception as exc:  # noqa: BLE001
        logger.error("watch_resume_failed", error=str(exc))
    yield
    try:
        from app.automation import watcher as _w

        if _w._task:
            _w._task.cancel()
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.telegram.delivery_bot import stop_background

        await stop_background(delivery_app)
    except Exception:  # noqa: BLE001
        pass
    logger.info("shutting_down_application")


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if not settings.is_production else None,
    redoc_url="/redoc" if not settings.is_production else None,
)

_origins = settings.cors_origins_list
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=False if _origins == ["*"] else True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"status": "ok", "service": settings.app_name}


# Import and include routers (populated as modules are completed)
from app.api import router as api_router  # noqa: E402

app.include_router(api_router, prefix=settings.api_v1_prefix)


# Serve the built admin UI (React SPA) when present
import os  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

_static_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
if os.path.isdir(_static_dir):
    _assets = os.path.join(_static_dir, "assets")
    if os.path.isdir(_assets):
        app.mount("/assets", StaticFiles(directory=_assets), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith(("api/", "docs", "openapi")):
            from fastapi import HTTPException
            raise HTTPException(status_code=404)
        candidate = os.path.normpath(os.path.join(_static_dir, full_path))
        if full_path and candidate.startswith(_static_dir) and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(os.path.join(_static_dir, "index.html"))
