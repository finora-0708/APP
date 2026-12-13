"""Media download and upload handler.

Downloads real files via the connected Telethon account (resolving authorized
bot links) and uploads them to the final channel. No message forwarding.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, events
from telethon.tl.types import (
    DocumentAttributeFilename,
    InputMediaUploadedDocument,
    InputMediaUploadedPhoto,
    Message,
    MessageMediaDocument,
    MessageMediaPhoto,
)

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.media_record import MediaRecord
from app.models.source_post import SourcePost
from app.automation import progress

logger = get_logger(__name__)


class MediaHandler:
    def __init__(self):
        self.settings = get_settings()
        self.temp_root = Path(self.settings.temp_media_dir)
        self.temp_root.mkdir(parents=True, exist_ok=True)

    def _job_dir(self, source_post_id: int) -> Path:
        d = self.temp_root / f"job_{source_post_id}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    async def download_media_from_message(
        self,
        client: TelegramClient,
        message: Message,
        dest_dir: Path,
    ) -> List[Dict[str, Any]]:
        """Download all media from a message (photo/video/document/album)."""
        files: List[Dict[str, Any]] = []
        if not message.media:
            return files

        try:
            progress.update(stage="downloading", file=f"message {message.id}", current=0, total=0)
            path = await client.download_media(
                message,
                file=str(dest_dir / ""),
                progress_callback=progress.callback("downloading", f"message {message.id}"),
            )
            if path:
                p = Path(path)
                file_type = "photo"
                mime = None
                file_name = p.name
                if isinstance(message.media, MessageMediaDocument):
                    file_type = "document"
                    doc = message.media.document
                    if doc:
                        mime = getattr(doc, "mime_type", None)
                        for attr in getattr(doc, "attributes", []) or []:
                            if isinstance(attr, DocumentAttributeFilename):
                                file_name = attr.file_name
                                break
                        if mime and mime.startswith("video/"):
                            file_type = "video"
                elif isinstance(message.media, MessageMediaPhoto):
                    file_type = "photo"

                files.append(
                    {
                        "path": str(p),
                        "file_type": file_type,
                        "file_name": file_name,
                        "mime_type": mime,
                        "file_size": p.stat().st_size if p.exists() else 0,
                    }
                )
        except Exception as exc:
            logger.error("download_failed", error=str(exc), message_id=message.id)
            raise

        return files

    async def resolve_bot_and_download(
        self,
        client: TelegramClient,
        bot_link: str,
        dest_dir: Path,
        timeout: float = 120.0,
    ) -> List[Dict[str, Any]]:
        """
        Open an authorized bot deep-link / start payload using the user account,
        wait for the bot to send media, and download the files.

        This interacts with the bot as a real user; it does not forward messages.
        """
        # Extract bot username and start payload if present
        # Supports: https://t.me/BotName?start=payload  or  @BotName
        bot_username = None
        start_payload = None
        if "t.me/" in bot_link:
            part = bot_link.split("t.me/")[-1]
            if "?" in part:
                bot_username = part.split("?")[0].lstrip("@")
                qs = part.split("?", 1)[1]
                for kv in qs.split("&"):
                    if kv.startswith("start="):
                        start_payload = kv.split("=", 1)[1]
            else:
                bot_username = part.lstrip("@").split("/")[0]
        elif bot_link.startswith("@"):
            bot_username = bot_link[1:]
        else:
            bot_username = bot_link

        if not bot_username:
            raise ValueError(f"Cannot parse bot from link: {bot_link}")

        entity = await client.get_entity(bot_username)
        received: List[Message] = []
        done = asyncio.Event()

        seen_ids: set = set()
        seen_media: set = set()

        def _media_key(m):
            md = m.media
            obj = getattr(md, "document", None) or getattr(md, "photo", None)
            return (type(obj).__name__, getattr(obj, "id", None)) if obj is not None else None

        async def handler(event):
            if event.message and event.message.media:
                key = _media_key(event.message)
                if event.message.id in seen_ids or (key and key in seen_media):
                    return  # same video delivered twice by the old bot: keep one
                seen_ids.add(event.message.id)
                if key:
                    seen_media.add(key)
                received.append(event.message)
                # Simple heuristic: if album, wait a bit more; else mark done
                if not getattr(event.message, "grouped_id", None):
                    done.set()

        client.add_event_handler(handler, events.NewMessage(from_users=entity))

        try:
            progress.update(stage="waiting_old_bot", file=None, current=0, total=0)
            if start_payload:
                await client.send_message(entity, f"/start {start_payload}")
            else:
                await client.send_message(entity, "/start")

            try:
                await asyncio.wait_for(done.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                # Still process whatever we got
                pass

            # Brief extra wait for albums
            await asyncio.sleep(2.0)

            files: List[Dict[str, Any]] = []
            for msg in received:
                files.extend(await self.download_media_from_message(client, msg, dest_dir))
            return files
        finally:
            client.remove_event_handler(handler)

    async def upload_files_to_channel(
        self,
        client: TelegramClient,
        channel_id: int,
        files: List[Dict[str, Any]],
        caption: Optional[str] = None,
    ) -> List[int]:
        """Upload real files to the final channel. Returns list of message IDs."""
        message_ids: List[int] = []
        for i, f in enumerate(files):
            path = f["path"]
            if not os.path.exists(path):
                logger.warning("missing_file_skip", path=path)
                continue

            cap = caption if i == 0 else None
            progress.update(
                stage="uploading", file=f.get("file_name") or os.path.basename(path),
                file_index=i + 1, file_count=len(files), current=0, total=f.get("file_size") or 0,
            )
            cb = progress.callback("uploading", f.get("file_name"))
            try:
                if f["file_type"] == "photo":
                    msg = await client.send_file(
                        channel_id,
                        path,
                        caption=cap,
                        force_document=False,
                        progress_callback=cb,
                    )
                else:
                    msg = await client.send_file(
                        channel_id,
                        path,
                        caption=cap,
                        force_document=f["file_type"] == "document",
                        supports_streaming=f["file_type"] == "video",
                        progress_callback=cb,
                    )
                if isinstance(msg, list):
                    message_ids.extend(m.id for m in msg)
                else:
                    message_ids.append(msg.id)
            except Exception as exc:
                logger.error("upload_failed", path=path, error=str(exc))
                raise

        return message_ids

    async def process_download_and_upload(
        self,
        session: AsyncSession,
        client: TelegramClient,
        source_post: SourcePost,
        final_channel_id: int,
        bot_link: Optional[str] = None,
        source_message: Optional[Message] = None,
    ) -> Tuple[List[int], List[MediaRecord]]:
        """
        Full download → upload cycle for one source post.
        Prefer downloading from the source message media if present;
        otherwise resolve the extracted bot link.
        """
        dest = self._job_dir(source_post.id)
        files: List[Dict[str, Any]] = []

        try:
            if source_message and source_message.media:
                files = await self.download_media_from_message(
                    client, source_message, dest
                )
            elif bot_link or source_post.extracted_url:
                link = bot_link or source_post.extracted_url
                files = await self.resolve_bot_and_download(client, link, dest)
            else:
                raise ValueError("No media source available")

            if not files:
                raise ValueError("No files downloaded")

            # Validate sizes
            max_bytes = self.settings.max_media_size_mb * 1024 * 1024
            for f in files:
                if f["file_size"] > max_bytes:
                    raise ValueError(
                        f"File {f['file_name']} exceeds max size "
                        f"({self.settings.max_media_size_mb} MB)"
                    )

            # Record media rows
            records: List[MediaRecord] = []
            for f in files:
                rec = MediaRecord(
                    source_post_id=source_post.id,
                    file_type=f["file_type"],
                    file_name=f["file_name"],
                    mime_type=f.get("mime_type"),
                    file_size=f["file_size"],
                    temp_path=f["path"],
                    status="downloaded",
                )
                session.add(rec)
                records.append(rec)
            await session.flush()

            source_post.status = "downloaded"
            source_post.media_count = len(files)
            await session.flush()

            # Upload
            message_ids = await self.upload_files_to_channel(
                client,
                final_channel_id,
                files,
                caption=source_post.cleaned_caption,
            )

            for rec, mid in zip(records, message_ids):
                rec.final_channel_id = final_channel_id
                rec.final_message_id = mid
                rec.status = "uploaded"
            source_post.status = "uploaded"
            await session.flush()

            return message_ids, records

        finally:
            # Cleanup is called explicitly after link generation / verification
            pass

    def cleanup_job(self, source_post_id: int) -> None:
        """Delete temporary files for a job."""
        d = self.temp_root / f"job_{source_post_id}"
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
            logger.info("temp_cleaned", source_post_id=source_post_id)

    def cleanup_stale(self, max_age_minutes: Optional[int] = None) -> int:
        """Remove temp dirs older than policy."""
        max_age = max_age_minutes or self.settings.media_cleanup_minutes
        cutoff = datetime.now(timezone.utc).timestamp() - (max_age * 60)
        removed = 0
        for child in self.temp_root.iterdir():
            if child.is_dir() and child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        return removed
