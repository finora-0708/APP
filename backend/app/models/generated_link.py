"""Unique collection links for delivery bot."""

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class GeneratedLink(Base):
    __tablename__ = "generated_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Cryptographically random unique identifier used in deep link
    # Format stays: https://t.me/DELIVERY_BOT?start=COLLECTION_UNIQUE_ID
    collection_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)

    source_post_id: Mapped[int] = mapped_column(ForeignKey("source_posts.id"), nullable=False)
    original_source_link: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Final channel message IDs (JSON list stored as text for simplicity)
    storage_channel_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    final_channel_message_ids: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON array
    file_count: Mapped[int] = mapped_column(Integer, default=0)

    status: Mapped[str] = mapped_column(
        String(30), default="active"
    )  # active, expired, disabled
    expiry_policy: Mapped[str] = mapped_column(String(50), default="none")  # none, days, permanent
    access_permissions: Mapped[str] = mapped_column(String(50), default="subscription_or_free")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    source_post = relationship("SourcePost", back_populates="generated_links")
    media_records = relationship("MediaRecord", back_populates="generated_link", lazy="selectin")
    delivery_logs = relationship("DeliveryLog", back_populates="generated_link", lazy="selectin")
