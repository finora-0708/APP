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
    is_sqlite = "sqlite" in settings.database_url
    eng = create_async_engine(
        settings.database_url,
        echo=settings.app_debug,
        pool_pre_ping=True,
        connect_args={"check_same_thread": False, "timeout": 30} if is_sqlite else {},
    )
    if is_sqlite:
        from sqlalchemy import event

        @event.listens_for(eng.sync_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _rec):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")  # readers don't block the writer
            cur.execute("PRAGMA busy_timeout=30000")  # wait instead of 'database is locked'
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()

    return eng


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
        sent_message,
        force_join,
        delivery_log,
        system_log,
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await ensure_columns()


async def ensure_columns() -> None:
    """Tiny migration: add columns that were introduced after a table was first created (SQLite)."""
    from sqlalchemy import text

    wanted = {
        "media_records": [("bot_file_id", "TEXT"), ("bot_file_type", "VARCHAR(20)")],
        "generated_links": [("storage_channel_id", "BIGINT")],
        "telegram_channels": [
            ("start_date", "DATETIME"),
            ("custom_image", "BLOB"),
            ("custom_image_ext", "VARCHAR(10)"),
        ],
    }
    async with engine.begin() as conn:
        if engine.dialect.name != "sqlite":
            return
        for table, cols in wanted.items():
            rows = (await conn.execute(text(f"PRAGMA table_info({table})"))).fetchall()
            have = {r[1] for r in rows}
            for name, typ in cols:
                if rows and name not in have:
                    await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {typ}"))
