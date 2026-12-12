"""User registration and lookup for delivery bot."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.user import User
from app.services.referral_service import ReferralService
from app.utils.ids import generate_referral_code

settings = get_settings()


class UserService:
    def __init__(self):
        self.referrals = ReferralService()

    async def get_or_create(
        self,
        session: AsyncSession,
        telegram_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        language_code: Optional[str] = None,
        referral_code: Optional[str] = None,
    ) -> User:
        result = await session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )
        user = result.scalar_one_or_none()
        if user:
            user.username = username or user.username
            user.first_name = first_name or user.first_name
            user.last_name = last_name or user.last_name
            user.last_active_at = datetime.now(timezone.utc)
            await session.flush()
            return user

        user = User(
            telegram_id=telegram_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
            language_code=language_code,
            free_executions_remaining=settings.default_free_executions,
            free_executions_used=0,
            referral_code=generate_referral_code(),
            is_admin=telegram_id in settings.admin_ids,
        )
        session.add(user)
        await session.flush()

        if referral_code:
            await self.referrals.apply_referral(session, user, referral_code)

        return user

    async def get_by_telegram_id(
        self, session: AsyncSession, telegram_id: int
    ) -> Optional[User]:
        result = await session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )
        return result.scalar_one_or_none()
