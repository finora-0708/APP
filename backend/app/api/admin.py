"""Admin API endpoints (shared by website and Admin Bot)."""

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models import (
    DeliveryLog,
    GeneratedLink,
    Payment,
    SourcePost,
    Subscription,
    User,
)

router = APIRouter()


@router.get("/stats")
async def overview_stats(db: AsyncSession = Depends(get_db)):
    """Dashboard overview numbers."""

    async def count(model, *filters):
        q = select(func.count()).select_from(model)
        for f in filters:
            q = q.where(f)
        result = await db.execute(q)
        return result.scalar() or 0

    total_users = await count(User)
    active_subs = await count(Subscription, Subscription.status == "active")
    free_users = await count(User, User.free_executions_remaining > 0)
    total_payments = await count(Payment)
    pending_payments = await count(Payment, Payment.status == "pending")
    approved_payments = await count(Payment, Payment.status == "approved")

    revenue_q = await db.execute(
        select(func.coalesce(func.sum(Payment.amount), 0)).where(Payment.status == "approved")
    )
    revenue = float(revenue_q.scalar() or 0)

    total_source = await count(SourcePost)
    completed_jobs = await count(SourcePost, SourcePost.status == "completed")
    failed_jobs = await count(SourcePost, SourcePost.status == "failed")
    total_links = await count(GeneratedLink)
    total_deliveries = await count(DeliveryLog, DeliveryLog.status == "completed")

    return {
        "total_users": total_users,
        "active_subscriptions": active_subs,
        "free_users": free_users,
        "total_payments": total_payments,
        "pending_payments": pending_payments,
        "approved_payments": approved_payments,
        "revenue_recorded": revenue,
        "total_source_posts": total_source,
        "successful_processing_jobs": completed_jobs,
        "failed_jobs": failed_jobs,
        "total_generated_links": total_links,
        "total_delivered_media_files": total_deliveries,
    }
