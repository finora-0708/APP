"""Application configuration using pydantic-settings."""

from functools import lru_cache
from typing import List, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "TelegramAutomation"
    app_env: str = "production"
    app_debug: bool = False
    secret_key: str = Field(..., min_length=32)
    api_v1_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:5173"

    # Encryption
    database_encryption_key: str = Field(..., description="Base64-encoded 32-byte AES key")
    telegram_session_encryption_key: Optional[str] = None

    # Telegram User Account (Telethon)
    telegram_api_id: int = 0
    telegram_api_hash: str = ""

    # Bots
    delivery_bot_token: str = ""
    admin_bot_token: str = ""
    admin_telegram_ids: str = ""

    # Channels (can be overridden via DB)
    source_channel_id: Optional[int] = None
    processing_channel_id: Optional[int] = None
    final_channel_id: Optional[int] = None

    # Database
    database_url: str = "sqlite+aiosqlite:///./data/app.db"

    # Redis / Celery
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    # GitHub encrypted storage
    github_token: str = ""
    github_repo_owner: str = ""
    github_repo_name: str = ""
    github_database_path: str = "database"
    github_sync_interval_minutes: int = 30
    github_branch: str = "main"

    # Media
    temp_media_dir: str = "/tmp/telegram_media"
    media_cleanup_minutes: int = 60
    max_media_size_mb: int = 2000

    # Subscription / Free usage
    default_free_executions: int = 3
    subscription_check_interval_minutes: int = 15

    # Backup
    backup_interval_hours: int = 12
    backup_retention_count: int = 30

    # Rate limiting
    delivery_rate_limit_per_user: int = 5
    delivery_rate_limit_window_seconds: int = 60

    # Server
    port: int = 8000

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def admin_ids(self) -> List[int]:
        if not self.admin_telegram_ids:
            return []
        return [int(x.strip()) for x in self.admin_telegram_ids.split(",") if x.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @field_validator("database_encryption_key")
    @classmethod
    def validate_encryption_key(cls, v: str) -> str:
        if not v:
            raise ValueError("DATABASE_ENCRYPTION_KEY is required")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
