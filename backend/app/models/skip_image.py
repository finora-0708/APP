"""Reference images uploaded on the website: a source post showing one of them is skipped."""

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Integer, LargeBinary, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SkipImage(Base):
    __tablename__ = "skip_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    phash: Mapped[str] = mapped_column(String(16), nullable=False)  # 64-bit difference hash, hex
    thumb: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)  # small JPEG for the website
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
