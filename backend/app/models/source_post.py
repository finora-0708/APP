"""Source posts read from Channel 1."""

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class SourcePost(Base):
    __tablename__ = "source_posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)

    # Extracted data
    original_caption: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    extracted_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cleaned_caption: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    media_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)  # photo, video, document, album
    media_count: Mapped[int] = mapped_column(Integer, default=0)

    status: Mapped[str] = mapped_column(
        String(40), default="pending", index=True
    )  # pending, processing, published_processing, downloaded, uploaded, completed, failed, skipped

    processing_channel_message_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)

    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    generated_links = relationship("GeneratedLink", back_populates="source_post", lazy="selectin")
    media_records = relationship("MediaRecord", back_populates="source_post", lazy="selectin")
