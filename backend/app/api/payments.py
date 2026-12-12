"""Payment and plan API routes."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.services.coupon_service import CouponService
from app.services.payment_service import PaymentService
from app.services.subscription_service import SubscriptionService
from app.services.user_service import UserService

router = APIRouter()
payments = PaymentService()
subs = SubscriptionService()
coupons = CouponService()
users = UserService()


class UTRSubmit(BaseModel):
    telegram_id: int
    plan_id: int
    utr_number: str = Field(..., min_length=4, max_length=100)
    coupon_code: str | None = None


class ApproveBody(BaseModel):
    admin_telegram_id: int
    notes: str | None = None


@router.get("/plans")
async def list_plans(db: AsyncSession = Depends(get_db)):
    plans = await subs.list_plans(db)
    return [
        {
            "id": p.id,
            "name": p.name,
            "price": float(p.price),
            "currency": p.currency,
            "duration_days": p.duration_days,
            "usage_limit": p.usage_limit,
            "unlimited": p.unlimited,
            "description": p.description,
        }
        for p in plans
    ]


@router.post("/payments/submit")
async def submit_payment(body: UTRSubmit, db: AsyncSession = Depends(get_db)):
    user = await users.get_by_telegram_id(db, body.telegram_id)
    if not user:
        raise HTTPException(400, "User not found. Open the delivery bot first.")
    discount = 0.0
    coupon = None
    if body.coupon_code:
        ok, msg, discount_val, coupon = await coupons.validate(
            db, body.coupon_code, body.plan_id, user.id
        )
        if not ok:
            raise HTTPException(400, msg)
        discount = discount_val or 0.0
    try:
        payment = await payments.create_payment_request(
            db, user, body.plan_id, body.utr_number, body.coupon_code, discount
        )
        if coupon:
            await coupons.redeem(db, coupon, user.id, payment.id, discount)
        await db.commit()
        return {"payment_id": payment.id, "status": payment.status, "amount": float(payment.amount)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/payments/pending")
async def pending_payments(db: AsyncSession = Depends(get_db)):
    items = await payments.list_pending(db)
    return [
        {
            "id": p.id,
            "user_telegram_id": p.user.telegram_id if p.user else None,
            "username": p.user.username if p.user else None,
            "plan_id": p.plan_id,
            "amount": float(p.amount),
            "utr_number": p.utr_number,
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in items
    ]


@router.post("/payments/{payment_id}/approve")
async def approve_payment(
    payment_id: int, body: ApproveBody, db: AsyncSession = Depends(get_db)
):
    try:
        p = await payments.approve(db, payment_id, body.admin_telegram_id, body.notes)
        await db.commit()
        return {"id": p.id, "status": p.status, "subscription_id": p.subscription_id}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/payments/{payment_id}/reject")
async def reject_payment(
    payment_id: int, body: ApproveBody, db: AsyncSession = Depends(get_db)
):
    try:
        p = await payments.reject(db, payment_id, body.admin_telegram_id, body.notes)
        await db.commit()
        return {"id": p.id, "status": p.status}
    except ValueError as e:
        raise HTTPException(400, str(e))
