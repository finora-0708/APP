"""Subscription lifecycle management."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.subscription import Plan, Subscription
from app.models.user import User

logger = get_logger(__name__)
settings = get_settings()


class SubscriptionService:
    async def get_active_subscription(
        self, session: AsyncSession, user_id: int
    ) -> Optional[Subscription]:
        now = datetime.now(timezone.utc)
        result = await session.execute(
            select(Subscription)
            .options(selectinload(Subscription.plan))
            .where(
                Subscription.user_id == user_id,
                Subscription.status == "active",
                Subscription.expires_at > now,
            )
            .order_by(Subscription.expires_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def user_can_execute(
        self, session: AsyncSession, user: User
    ) -> Dict[str, Any]:
        """Check free usage or active subscription."""
        sub = await self.get_active_subscription(session, user.id)
        if sub:
            if sub.usage_limit is not None and sub.usage_count >= sub.usage_limit:
                return {
                    "allowed": False,
                    "reason": "subscription_usage_exhausted",
                    "subscription": sub,
                }
            return {
                "allowed": True,
                "reason": "subscription",
                "subscription": sub,
                "free": False,
            }

        if user.free_executions_remaining > 0:
            return {
                "allowed": True,
                "reason": "free",
                "subscription": None,
                "free": True,
            }

        return {
            "allowed": False,
            "reason": "no_access",
            "subscription": None,
        }

    async def consume_execution(
        self, session: AsyncSession, user: User, used_free: bool, sub: Optional[Subscription]
    ) -> None:
        if used_free:
            user.free_executions_remaining = max(0, user.free_executions_remaining - 1)
            user.free_executions_used += 1
        elif sub:
            sub.usage_count += 1
        await session.flush()

    async def activate_subscription(
        self,
        session: AsyncSession,
        user_id: int,
        plan_id: int,
        admin_id: Optional[int] = None,
        notes: Optional[str] = None,
    ) -> Subscription:
        plan = await session.get(Plan, plan_id)
        if not plan:
            raise ValueError("Plan not found")

        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=plan.duration_days)

        # Expire any existing active subs for this user
        result = await session.execute(
            select(Subscription).where(
                Subscription.user_id == user_id,
                Subscription.status == "active",
            )
        )
        for old in result.scalars().all():
            old.status = "expired"

        sub = Subscription(
            user_id=user_id,
            plan_id=plan_id,
            status="active",
            starts_at=now,
            expires_at=expires,
            usage_limit=None if plan.unlimited else plan.usage_limit,
            usage_count=0,
            activated_by_admin_id=admin_id,
            notes=notes,
        )
        session.add(sub)
        await session.flush()
        logger.info(
            "subscription_activated",
            user_id=user_id,
            plan_id=plan_id,
            expires=expires.isoformat(),
        )
        return sub

    async def extend_subscription(
        self, session: AsyncSession, sub_id: int, extra_days: int, admin_id: Optional[int] = None
    ) -> Subscription:
        sub = await session.get(Subscription, sub_id)
        if not sub:
            raise ValueError("Subscription not found")
        base = sub.expires_at or datetime.now(timezone.utc)
        if base < datetime.now(timezone.utc):
            base = datetime.now(timezone.utc)
        sub.expires_at = base + timedelta(days=extra_days)
        sub.status = "active"
        if admin_id:
            sub.activated_by_admin_id = admin_id
        await session.flush()
        return sub

    async def expire_due_subscriptions(self, session: AsyncSession) -> int:
        now = datetime.now(timezone.utc)
        result = await session.execute(
            select(Subscription).where(
                Subscription.status == "active",
                Subscription.expires_at <= now,
            )
        )
        count = 0
        for sub in result.scalars().all():
            sub.status = "expired"
            count += 1
        await session.flush()
        return count

    async def list_plans(self, session: AsyncSession, active_only: bool = True) -> List[Plan]:
        q = select(Plan).order_by(Plan.sort_order, Plan.price)
        if active_only:
            q = q.where(Plan.is_active == True)  # noqa: E712
        result = await session.execute(q)
        return list(result.scalars().all())

    async def seed_default_plans(self, session: AsyncSession) -> None:
        from sqlalchemy import func
        result = await session.execute(select(func.count()).select_from(Plan))
        if (result.scalar() or 0) > 0:
            return
        defaults = [
            Plan(name="Basic", price=49, duration_days=7, usage_limit=50, description="₹49 / 7 days", sort_order=1),
            Plan(name="Pro", price=99, duration_days=30, usage_limit=300, description="₹99 / 30 days", sort_order=2),
            Plan(name="Premium", price=249, duration_days=90, unlimited=True, description="₹249 / 90 days – unlimited", sort_order=3),
        ]
        for p in defaults:
            session.add(p)
        await session.flush()
