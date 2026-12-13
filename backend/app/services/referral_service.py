"""Referral system."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.referral import Referral
from app.models.user import User
from app.utils.ids import generate_referral_code

logger = get_logger(__name__)
settings = get_settings()

# Configurable defaults (can be moved to AutomationSettings later)



class ReferralService:
    async def ensure_referral_code(self, session: AsyncSession, user: User) -> str:
        if user.referral_code:
            return user.referral_code
        code = generate_referral_code()
        while True:
            exists = await session.execute(
                select(User).where(User.referral_code == code)
            )
            if exists.scalar_one_or_none() is None:
                break
            code = generate_referral_code()
        user.referral_code = code
        await session.flush()
        return code

    async def apply_referral(
        self, session: AsyncSession, new_user: User, referral_code: str
    ) -> Optional[Referral]:
        if not referral_code:
            return None
        result = await session.execute(
            select(User).where(User.referral_code == referral_code)
        )
        referrer = result.scalar_one_or_none()
        if not referrer or referrer.id == new_user.id:
            return None  # self-referral blocked

        # Already referred?
        existing = await session.execute(
            select(Referral).where(Referral.referred_id == new_user.id)
        )
        if existing.scalar_one_or_none():
            return None

        from app.services.runtime_config import get_cfg

        reward_credits = await get_cfg("referral_reward_credits")
        ref = Referral(
            referrer_id=referrer.id,
            referred_id=new_user.id,
            status="registered",
        )
        session.add(ref)
        new_user.referred_by_id = referrer.id
        # Wallet credit is given immediately when the invited user joins
        referrer.free_executions_remaining += reward_credits
        ref.status = "rewarded"
        ref.reward_type = "free_executions"
        ref.reward_value = reward_credits
        ref.rewarded_at = datetime.now(timezone.utc)
        await session.flush()
        logger.info("referral_rewarded", referrer=referrer.id, referred=new_user.id,
                    credits=reward_credits)
        return ref

    async def reward_eligible(
        self, session: AsyncSession, referred_user_id: int
    ) -> Optional[Referral]:
        """Call after referred user completes first successful delivery."""
        result = await session.execute(
            select(Referral).where(
                Referral.referred_id == referred_user_id,
                Referral.status == "registered",
            )
        )
        ref = result.scalar_one_or_none()
        if not ref:
            return None

        referrer = await session.get(User, ref.referrer_id)
        if not referrer:
            return None

        from app.services.runtime_config import get_cfg

        reward_credits = await get_cfg("referral_reward_credits")
        referrer.free_executions_remaining += reward_credits
        ref.status = "rewarded"
        ref.reward_type = "free_executions"
        ref.reward_value = reward_credits
        ref.rewarded_at = datetime.now(timezone.utc)
        await session.flush()
        logger.info(
            "referral_rewarded",
            referrer=referrer.id,
            reward=reward_credits,
        )
        return ref

    async def stats(self, session: AsyncSession, user_id: int) -> Dict[str, Any]:
        total = await session.execute(
            select(func.count()).select_from(Referral).where(Referral.referrer_id == user_id)
        )
        rewarded = await session.execute(
            select(func.count())
            .select_from(Referral)
            .where(Referral.referrer_id == user_id, Referral.status == "rewarded")
        )
        return {
            "total_invitations": total.scalar() or 0,
            "successful_rewards": rewarded.scalar() or 0,
        }
