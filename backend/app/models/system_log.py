"""System and admin action logs."""

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SystemLog(Base):
    __tablename__ = "system_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    level: Mapped[str] = mapped_column(String(20), default="info")  # debug, info, warning, error
    category: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # auth, automation, payment, backup, github_sync, delivery, admin
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON
    actor_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # admin telegram id or system
    actor_type: Mapped[str] = mapped_column(String(20), default="system")  # system, admin, user

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
