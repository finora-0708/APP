"""Individual media files associated with a collection."""

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class MediaRecord(Base):
    __tablename__ = "media_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_post_id: Mapped[int] = mapped_column(ForeignKey("source_posts.id"), nullable=False)
    generated_link_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("generated_links.id"), nullable=True
    )

    # Final channel location
    final_channel_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    final_message_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)

    file_type: Mapped[str] = mapped_column(String(50), nullable=False)  # photo, video, document
    file_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    mime_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    file_size: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    file_unique_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Delivery bot's own file_id (captured when the account forwards the file to the bot)
    bot_file_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    bot_file_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    # Temporary path used during processing (cleaned after upload)
    temp_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(30), default="pending"
    )  # pending, downloaded, uploaded, failed, cleaned

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    source_post = relationship("SourcePost", back_populates="media_records")
    generated_link = relationship("GeneratedLink", back_populates="media_records")
