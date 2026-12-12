"""Referral system."""

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Referral(Base):
    __tablename__ = "referrals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    referrer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    referred_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, unique=True)

    status: Mapped[str] = mapped_column(
        String(30), default="registered"
    )  # registered, eligible, rewarded
    reward_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)  # free_executions, subscription_days
    reward_value: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rewarded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
