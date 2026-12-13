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
    # Required in production – set SECRET_KEY in Railway Variables
    secret_key: str = Field(
        default="CHANGE_ME_SET_SECRET_KEY_IN_RAILWAY_ENV_AT_LEAST_32_CHARS"
    )
    api_v1_prefix: str = "/api/v1"
    cors_origins: str = "*"

    # Encryption – set DATABASE_ENCRYPTION_KEY in Railway (base64 32 bytes)
    database_encryption_key: str = Field(
        default=""  # validated at runtime; empty means not configured
    )
    telegram_session_encryption_key: Optional[str] = None

    # Telegram User Account (Telethon)
    telegram_api_id: int = 0
    telegram_api_hash: str = ""

    # Bots
    delivery_bot_token: str = ""
    delivery_bot_username: str = ""  # optional; auto-detected from token if empty
    admin_bot_token: str = ""
    admin_telegram_ids: str = ""

    # Channels (can be overridden via DB / admin UI)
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
    referral_reward_credits: int = 3
    upi_id: str = ""
    delivery_ttl_minutes: int = 30
    support_bot_username: str = "Kfc_corn_chat_bot"  # "Powered By" link + Help > Contact Support
    protect_content: bool = True  # block forward/copy/save of delivered files
    upi_payee_name: str = ""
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
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def admin_ids(self) -> List[int]:
        if not self.admin_telegram_ids:
            return []
        return [int(x.strip()) for x in self.admin_telegram_ids.split(",") if x.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def encryption_configured(self) -> bool:
        return bool(self.database_encryption_key and len(self.database_encryption_key) >= 16)


@lru_cache
def get_settings() -> Settings:
    return Settings()
