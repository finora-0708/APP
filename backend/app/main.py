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
    yield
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
