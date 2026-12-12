"""SQLAlchemy async engine and session management."""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


def _make_engine():
    settings = get_settings()
    return create_async_engine(
        settings.database_url,
        echo=settings.app_debug,
        pool_pre_ping=True,
        connect_args={"check_same_thread": False}
        if "sqlite" in settings.database_url
        else {},
    )


engine = _make_engine()

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    """Create all tables."""
    from app.models import (  # noqa: F401
        user,
        subscription,
        payment,
        telegram_account,
        channel,
        source_post,
        generated_link,
        media_record,
        referral,
        coupon,
        automation,
        delivery_log,
        system_log,
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
