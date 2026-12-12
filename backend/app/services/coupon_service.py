"""Coupon validation and redemption."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models.coupon import Coupon, CouponRedemption
from app.models.subscription import Plan

logger = get_logger(__name__)


class CouponService:
    async def validate(
        self, session: AsyncSession, code: str, plan_id: int, user_id: int
    ) -> Tuple[bool, str, Optional[float], Optional[Coupon]]:
        result = await session.execute(
            select(Coupon).where(Coupon.code == code.strip().upper())
        )
        coupon = result.scalar_one_or_none()
        if not coupon:
            return False, "Invalid coupon code", None, None
        if not coupon.is_active:
            return False, "Coupon is inactive", None, None

        now = datetime.now(timezone.utc)
        if coupon.starts_at and coupon.starts_at > now:
            return False, "Coupon not yet active", None, None
        if coupon.expires_at and coupon.expires_at < now:
            return False, "Coupon has expired", None, None
        if coupon.max_uses is not None and coupon.current_uses >= coupon.max_uses:
            return False, "Coupon usage limit reached", None, None

        if coupon.allowed_plan_ids:
            allowed = [int(x) for x in coupon.allowed_plan_ids.split(",") if x.strip()]
            if plan_id not in allowed:
                return False, "Coupon not valid for this plan", None, None

        # One redemption per user per coupon
        prev = await session.execute(
            select(CouponRedemption).where(
                CouponRedemption.coupon_id == coupon.id,
                CouponRedemption.user_id == user_id,
            )
        )
        if prev.scalar_one_or_none():
            return False, "You have already used this coupon", None, None

        plan = await session.get(Plan, plan_id)
        if not plan:
            return False, "Plan not found", None, None

        price = float(plan.price)
        if coupon.discount_type == "percentage":
            discount = round(price * float(coupon.discount_value) / 100.0, 2)
        else:
            discount = float(coupon.discount_value)
        discount = min(discount, price)
        return True, "OK", discount, coupon

    async def redeem(
        self,
        session: AsyncSession,
        coupon: Coupon,
        user_id: int,
        payment_id: int,
        discount: float,
    ) -> CouponRedemption:
        coupon.current_uses += 1
        red = CouponRedemption(
            coupon_id=coupon.id,
            user_id=user_id,
            payment_id=payment_id,
            discount_applied=discount,
        )
        session.add(red)
        await session.flush()
        return red
