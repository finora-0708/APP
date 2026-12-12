"""Core three-channel automation pipeline.

CHANNEL 1 = Source
CHANNEL 2 = Processing
CHANNEL 3 = Final media

Pipeline steps:
1. Read source posts (oldest → newest)
2. Extract clickable URL from caption / buttons
3. Publish cleaned post to processing channel
4. Resolve authorized bot link & download media
5. Upload real files to final channel
6. Generate unique collection link
7. Cleanup temporary files
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon.tl.types import Message, MessageMediaPhoto, MessageMediaDocument

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.generated_link import GeneratedLink
from app.models.media_record import MediaRecord
from app.models.source_post import SourcePost
from app.telegram import TelegramClientManager
from app.utils.ids import generate_collection_id

logger = get_logger(__name__)

# Common URL patterns in captions
URL_RE = re.compile(
    r"https?://[^\s<>\"']+|tg://[^\s<>\"']+",
    re.IGNORECASE,
)
MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")


class AutomationPipeline:
    def __init__(self):
        self.settings = get_settings()
        self.client_manager = TelegramClientManager()
        self._running = False
        self._paused = False

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._paused

    def pause(self):
        self._paused = True

    def resume(self):
        self._paused = False

    def stop(self):
        self._running = False
        self._paused = False

    # ------------------------------------------------------------------
    # Link extraction
    # ------------------------------------------------------------------
    def extract_url_from_message(self, message: Message) -> Optional[str]:
        """Extract the primary clickable URL from a source message."""
        # 1. Inline / reply markup buttons
        if message.reply_markup:
            try:
                for row in message.reply_markup.rows:
                    for btn in row.buttons:
                        url = getattr(btn, "url", None)
                        if url:
                            return url
            except Exception:
                pass

        text = message.message or message.raw_text or ""
        if not text:
            return None

        # 2. Markdown links [text](url)
        md = MARKDOWN_LINK_RE.search(text)
        if md:
            return md.group(2)

        # 3. Entities (MessageEntityTextUrl / MessageEntityUrl)
        if message.entities:
            for ent in message.entities:
                url = getattr(ent, "url", None)
                if url:
                    return url
                # MessageEntityUrl – extract from text by offset/length
                if ent.__class__.__name__ == "MessageEntityUrl":
                    try:
                        return text[ent.offset : ent.offset + ent.length]
                    except Exception:
                        pass

        # 4. Plain regex fallback
        match = URL_RE.search(text)
        if match:
            return match.group(0).rstrip(").,]")

        return None

    def clean_caption(self, caption: Optional[str], keep_url: Optional[str] = None) -> str:
        """Remove common promotional noise while keeping useful info + URL."""
        if not caption:
            return keep_url or ""

        lines = caption.splitlines()
        cleaned = []
        skip_patterns = [
            r"powered\s+by",
            r"@\w*hub\w*",
            r"download\s+\d+\s+file",
            r"click\s*[✔️✅]",
        ]
        for line in lines:
            lower = line.lower().strip()
            if any(re.search(p, lower) for p in skip_patterns):
                continue
            cleaned.append(line)

        result = "\n".join(cleaned).strip()
        if keep_url and keep_url not in result:
            result = (result + "\n\n" + keep_url).strip()
        return result

    # ------------------------------------------------------------------
    # Pipeline steps (skeletons – full download/upload in next iteration)
    # ------------------------------------------------------------------
    async def process_source_message(
        self,
        session: AsyncSession,
        client: TelegramClient,
        message: Message,
        source_channel_id: int,
        processing_channel_id: int,
        final_channel_id: int,
    ) -> Optional[SourcePost]:
        """Process a single source message through the full pipeline."""

        # Idempotency check
        existing = await session.execute(
            select(SourcePost).where(
                SourcePost.channel_id == source_channel_id,
                SourcePost.message_id == message.id,
            )
        )
        post = existing.scalar_one_or_none()
        if post and post.status in ("completed", "processing", "uploaded"):
            logger.info("skip_already_processed", message_id=message.id)
            return post

        url = self.extract_url_from_message(message)
        caption = message.message or message.raw_text or ""

        if post is None:
            post = SourcePost(
                channel_id=source_channel_id,
                message_id=message.id,
                original_caption=caption,
                extracted_url=url,
                cleaned_caption=self.clean_caption(caption, url),
                media_type=self._detect_media_type(message),
                media_count=1 if message.media else 0,
                status="pending",
            )
            session.add(post)
            await session.flush()

        if not url:
            post.status = "skipped"
            post.error_message = "No extractable URL"
            await session.flush()
            return post

        try:
            post.status = "processing"
            await session.flush()

            # Step 2: Publish to processing channel
            # (Full implementation will send media + cleaned caption)
            post.status = "published_processing"
            await session.flush()

            # Step 3–4: Download media via authorized bot interaction
            # and upload to final channel – implemented in media_handler
            # Placeholder: mark for worker
            post.status = "pending_download"
            await session.flush()

            logger.info(
                "source_post_queued",
                message_id=message.id,
                url=url[:80] if url else None,
            )
            return post

        except Exception as exc:
            post.status = "failed"
            post.error_message = str(exc)
            post.retry_count += 1
            await session.flush()
            logger.error("process_failed", message_id=message.id, error=str(exc))
            return post

    def _detect_media_type(self, message: Message) -> str:
        if not message.media:
            return "none"
        if isinstance(message.media, MessageMediaPhoto):
            return "photo"
        if isinstance(message.media, MessageMediaDocument):
            return "document"
        return "other"

    async def create_collection_link(
        self,
        session: AsyncSession,
        source_post: SourcePost,
        final_message_ids: List[int],
        file_count: int,
    ) -> GeneratedLink:
        """Create a unique deep-link mapping for the delivery bot."""
        collection_id = generate_collection_id()

        # Ensure uniqueness
        while True:
            exists = await session.execute(
                select(GeneratedLink).where(GeneratedLink.collection_id == collection_id)
            )
            if exists.scalar_one_or_none() is None:
                break
            collection_id = generate_collection_id()

        link = GeneratedLink(
            collection_id=collection_id,
            source_post_id=source_post.id,
            original_source_link=source_post.extracted_url,
            final_channel_message_ids=json.dumps(final_message_ids),
            file_count=file_count,
            status="active",
        )
        session.add(link)
        await session.flush()

        source_post.status = "completed"
        source_post.completed_at = datetime.now(timezone.utc)
        await session.flush()

        logger.info(
            "collection_link_created",
            collection_id=collection_id,
            source_post_id=source_post.id,
            files=file_count,
        )
        return link

    async def run_batch(
        self,
        session: AsyncSession,
        source_channel_id: int,
        processing_channel_id: int,
        final_channel_id: int,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """Process up to `limit` unprocessed source messages."""
        self._running = True
        client = await self.client_manager.ensure_connected(session)

        processed = 0
        success = 0
        failed = 0

        try:
            # Iterate oldest first
            async for message in client.iter_messages(
                source_channel_id, reverse=True, limit=limit
            ):
                if not self._running:
                    break
                while self._paused:
                    await asyncio.sleep(1)

                if not message.media and not (message.message or message.raw_text):
                    continue

                post = await self.process_source_message(
                    session,
                    client,
                    message,
                    source_channel_id,
                    processing_channel_id,
                    final_channel_id,
                )
                processed += 1
                if post and post.status in ("completed", "pending_download", "published_processing"):
                    success += 1
                elif post and post.status == "failed":
                    failed += 1

                await asyncio.sleep(0.5)  # polite rate limit

        finally:
            self._running = False

        return {
            "processed": processed,
            "success": success,
            "failed": failed,
            "running": self._running,
        }
