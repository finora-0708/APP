"""UPI payment request and admin approval flow."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.logging import get_logger
from app.models.payment import Payment
from app.models.subscription import Plan
from app.models.user import User
from app.services.subscription_service import SubscriptionService

logger = get_logger(__name__)


class PaymentService:
    def __init__(self):
        self.subs = SubscriptionService()

    async def create_payment_request(
        self,
        session: AsyncSession,
        user: User,
        plan_id: int,
        utr_number: str,
        coupon_code: Optional[str] = None,
        discount_amount: float = 0.0,
    ) -> Payment:
        plan = await session.get(Plan, plan_id)
        if not plan or not plan.is_active:
            raise ValueError("Invalid or inactive plan")

        amount = float(plan.price) - discount_amount
        if amount < 0:
            amount = 0

        payment = Payment(
            user_id=user.id,
            plan_id=plan_id,
            amount=amount,
            currency=plan.currency or "INR",
            utr_number=utr_number.strip(),
            status="pending",
            coupon_code=coupon_code,
            discount_amount=discount_amount,
        )
        session.add(payment)
        await session.flush()
        logger.info(
            "payment_requested",
            user_id=user.id,
            plan_id=plan_id,
            amount=amount,
            utr=utr_number[-4:].rjust(len(utr_number), "*"),
        )
        return payment

    async def list_pending(self, session: AsyncSession) -> List[Payment]:
        result = await session.execute(
            select(Payment)
            .options(selectinload(Payment.user))
            .where(Payment.status == "pending")
            .order_by(Payment.created_at.asc())
        )
        return list(result.scalars().all())

    async def approve(
        self,
        session: AsyncSession,
        payment_id: int,
        admin_id: int,
        notes: Optional[str] = None,
    ) -> Payment:
        payment = await session.get(Payment, payment_id)
        if not payment:
            raise ValueError("Payment not found")
        if payment.status != "pending":
            raise ValueError(f"Payment already {payment.status}")

        payment.status = "approved"
        payment.admin_id = admin_id
        payment.admin_notes = notes
        payment.processed_at = datetime.now(timezone.utc)

        sub = await self.subs.activate_subscription(
            session,
            user_id=payment.user_id,
            plan_id=payment.plan_id,
            admin_id=admin_id,
            notes=f"Payment #{payment.id}",
        )
        payment.subscription_id = sub.id
        await session.flush()
        logger.info("payment_approved", payment_id=payment_id, admin_id=admin_id)
        return payment

    async def reject(
        self,
        session: AsyncSession,
        payment_id: int,
        admin_id: int,
        notes: Optional[str] = None,
    ) -> Payment:
        payment = await session.get(Payment, payment_id)
        if not payment:
            raise ValueError("Payment not found")
        if payment.status != "pending":
            raise ValueError(f"Payment already {payment.status}")

        payment.status = "rejected"
        payment.admin_id = admin_id
        payment.admin_notes = notes
        payment.processed_at = datetime.now(timezone.utc)
        await session.flush()
        logger.info("payment_rejected", payment_id=payment_id, admin_id=admin_id)
        return payment
