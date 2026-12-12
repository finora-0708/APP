"""Delivery tracking for the user-facing bot."""

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class DeliveryLog(Base):
    __tablename__ = "delivery_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    generated_link_id: Mapped[int] = mapped_column(
        ForeignKey("generated_links.id"), nullable=False, index=True
    )
    collection_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    status: Mapped[str] = mapped_column(
        String(30), default="started"
    )  # started, in_progress, completed, failed, rate_limited, no_access
    files_sent: Mapped[int] = mapped_column(Integer, default=0)
    files_failed: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    used_free_execution: Mapped[bool] = mapped_column(default=False)
    used_subscription: Mapped[bool] = mapped_column(default=False)

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="delivery_logs")
    generated_link = relationship("GeneratedLink", back_populates="delivery_logs")
