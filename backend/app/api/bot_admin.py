"""Website admin for the delivery bot: UPI, users, plans (and benefits), bot messages."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.referral import Referral
from app.models.subscription import Plan, Subscription
from app.models.user import User
from app.services import runtime_config as rc

router = APIRouter()


# ------------------------------------------------------------------ config (UPI etc.)
@router.get("/config")
async def get_config():
    cfg = await rc.get_config()
    return {"values": cfg, "fields": {k: {"type": v[0].__name__, "label": v[1]} for k, v in rc.CONFIG_FIELDS.items()}}


class ConfigBody(BaseModel):
    values: Dict[str, Any]


@router.put("/config")
async def put_config(body: ConfigBody):
    try:
        await rc.set_config(body.values)
    except ValueError:
        raise HTTPException(400, "Please enter valid numbers")
    return {"ok": True, "values": await rc.get_config()}


# ------------------------------------------------------------------ messages
@router.get("/messages")
async def list_messages():
    return await rc.get_messages()


class MessageBody(BaseModel):
    text: Optional[str] = None  # empty/None = restore default


@router.put("/messages/{key}")
async def put_message(key: str, body: MessageBody):
    try:
        await rc.set_message(key, body.text)
    except KeyError:
        raise HTTPException(404, "Unknown message")
    return {"ok": True}


# ------------------------------------------------------------------ plans
class PlanBody(BaseModel):
    name: str
    price: float
    duration_days: int
    benefits: str = ""  # one benefit per line
    is_active: bool = True
    sort_order: int = 0


def _plan_out(p: Plan) -> Dict[str, Any]:
    return {
        "id": p.id, "name": p.name, "price": float(p.price), "duration_days": p.duration_days,
        "benefits": "" if (p.description or "").startswith("₹") else (p.description or ""), "is_active": p.is_active, "sort_order": p.sort_order,
    }


@router.get("/plans")
async def list_plans(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Plan).order_by(Plan.sort_order, Plan.price))).scalars().all()
    return [_plan_out(p) for p in rows]


def _apply(p: Plan, b: PlanBody) -> None:
    if b.price <= 0 or b.duration_days <= 0 or not b.name.strip():
        raise HTTPException(400, "Name, price and days are required")
    p.name = b.name.strip()
    p.price = b.price
    p.currency = "INR"
    p.duration_days = b.duration_days
    p.description = b.benefits.strip()
    p.unlimited = True
    p.usage_limit = None
    p.is_active = b.is_active
    p.sort_order = b.sort_order


@router.post("/plans")
async def create_plan(body: PlanBody, db: AsyncSession = Depends(get_db)):
    p = Plan(name=body.name)
    _apply(p, body)
    db.add(p)
    await db.flush()
    return _plan_out(p)


@router.put("/plans/{plan_id}")
async def update_plan(plan_id: int, body: PlanBody, db: AsyncSession = Depends(get_db)):
    p = await db.get(Plan, plan_id)
    if not p:
        raise HTTPException(404, "Plan not found")
    _apply(p, body)
    await db.flush()
    return _plan_out(p)


@router.delete("/plans/{plan_id}")
async def delete_plan(plan_id: int, db: AsyncSession = Depends(get_db)):
    p = await db.get(Plan, plan_id)
    if not p:
        return {"ok": True}
    used = (await db.execute(select(func.count()).select_from(Subscription).where(Subscription.plan_id == plan_id))).scalar()
    if used:
        p.is_active = False  # keep history of purchases, just hide the plan
        return {"ok": True, "deactivated": True}
    await db.delete(p)
    return {"ok": True}


# ------------------------------------------------------------------ users
@router.get("/users")
async def list_users(q: str = "", limit: int = 100, db: AsyncSession = Depends(get_db)):
    from datetime import datetime, timezone

    stmt = select(User).order_by(User.created_at.desc()).limit(min(limit, 500))
    if q.strip():
        like = f"%{q.strip()}%"
        conds = [User.username.ilike(like), User.first_name.ilike(like)]
        if q.strip().isdigit():
            conds.append(User.telegram_id == int(q.strip()))
        stmt = stmt.where(or_(*conds))
    users = (await db.execute(stmt)).scalars().all()
    now = datetime.now(timezone.utc)
    out: List[Dict[str, Any]] = []
    for u in users:
        sub = (
            await db.execute(
                select(Subscription).where(Subscription.user_id == u.id, Subscription.status == "active")
                .order_by(Subscription.expires_at.desc())
            )
        ).scalars().first()
        plan_name = None
        if sub and sub.expires_at:
            exp = sub.expires_at if sub.expires_at.tzinfo else sub.expires_at.replace(tzinfo=timezone.utc)
            if exp > now:
                p = await db.get(Plan, sub.plan_id)
                plan_name = f"{p.name if p else 'Premium'} until {exp:%d %b %Y}"
        refs = (await db.execute(select(func.count()).select_from(Referral).where(Referral.referrer_id == u.id))).scalar() or 0
        out.append({
            "id": u.id, "telegram_id": u.telegram_id, "username": u.username,
            "name": " ".join(x for x in [u.first_name, u.last_name] if x),
            "credits": u.free_executions_remaining, "used": u.free_executions_used,
            "plan": plan_name, "referrals": refs, "blocked": u.is_blocked,
            "joined": u.created_at.isoformat() if u.created_at else None,
        })
    total = (await db.execute(select(func.count()).select_from(User))).scalar() or 0
    return {"total": total, "users": out}


class UserUpdate(BaseModel):
    credits: Optional[int] = None
    blocked: Optional[bool] = None


@router.put("/users/{user_id}")
async def update_user(user_id: int, body: UserUpdate, db: AsyncSession = Depends(get_db)):
    u = await db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    if body.credits is not None:
        u.free_executions_remaining = max(0, body.credits)
    if body.blocked is not None:
        u.is_blocked = body.blocked
    return {"ok": True}
