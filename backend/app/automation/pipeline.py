"""Four-channel automation pipeline.

CHANNEL 1 = Source      (old posts with old bot links)
CHANNEL 2 = Processing  (image + detected old link, cleaned caption)
CHANNEL 3 = Storage     (videos downloaded via the old bot are stored here)
CHANNEL 4 = Final       (image + NEW delivery-bot link)

Per post:
1. Read source post, extract the old bot link, grab its image
2. Publish image + detected link to Processing
3. Open the old bot link with the user account, download the videos
4. Upload the videos to Storage
5. Create a collection id -> Storage message ids (kept in DB, synced to GitHub)
6. Publish image + new delivery-bot link to Final
7. Cleanup temp files

When someone opens the new link, the delivery bot copies the videos from Storage.
"""

from __future__ import annotations

import html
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

from app.automation import progress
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


_RUN_LOCK = asyncio.Lock()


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
    def extract_urls_from_message(self, message: Message) -> List[str]:
        """All clickable links of a post, in reading order, without duplicates.

        Looks at the caption text (plain, hidden/markdown and entity links) and at the
        inline buttons (e.g. a "Click" button). When some links are bot deep links
        (?start=...), only those are returned, so promo links are not processed.
        """
        found: List[str] = []

        def add(u: Optional[str]) -> None:
            if u:
                u = u.strip().rstrip(").,]")
                if u and u not in found:
                    found.append(u)

        text = message.message or message.raw_text or ""
        # hidden links and typed links, ordered by position in the text
        spots: List[Tuple[int, str]] = []
        for ent in message.entities or []:
            off = getattr(ent, "offset", 0)
            url = getattr(ent, "url", None)
            if url:
                spots.append((off, url))
            elif ent.__class__.__name__ == "MessageEntityUrl":
                try:
                    spots.append((off, text[ent.offset : ent.offset + ent.length]))
                except Exception:  # noqa: BLE001
                    pass
        for m in MARKDOWN_LINK_RE.finditer(text):
            spots.append((m.start(), m.group(2)))
        for m in URL_RE.finditer(text):
            spots.append((m.start(), m.group(0)))
        for _, u in sorted(spots, key=lambda x: x[0]):
            add(u)
        # buttons under the post
        if message.reply_markup:
            try:
                for row in message.reply_markup.rows:
                    for btn in row.buttons:
                        add(getattr(btn, "url", None))
            except Exception:  # noqa: BLE001
                pass

        deep = [u for u in found if re.search(r"[?&]start=", u)]
        if deep:
            return deep
        return found[:1]

    def extract_url_from_message(self, message: Message) -> Optional[str]:
        urls = self.extract_urls_from_message(message)
        return urls[0] if urls else None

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
    async def _delivery_bot_username(self) -> str:
        if self.settings.delivery_bot_username:
            return self.settings.delivery_bot_username.lstrip("@")
        if not self.settings.delivery_bot_token:
            raise RuntimeError("Set DELIVERY_BOT_TOKEN (or DELIVERY_BOT_USERNAME) to build new links")
        from telegram import Bot

        me = await Bot(self.settings.delivery_bot_token).get_me()
        return me.username

    async def ensure_bot_admin(
        self, client: TelegramClient, channel_ids: List[int]
    ) -> Dict[str, str]:
        """Make the delivery bot an admin in the given channels (the account must be able to add admins)."""
        result: Dict[str, str] = {}
        try:
            bot_name = await self._delivery_bot_username()
            bot = await client.get_entity(bot_name)
        except Exception as exc:  # noqa: BLE001
            msg = f"cannot find delivery bot: {exc}"
            for cid in channel_ids:
                result[str(cid)] = msg
            return result
        for cid in channel_ids:
            try:
                ent = await client.get_entity(cid)
                await client.edit_admin(
                    ent, bot, is_admin=True, title="Bot",
                    post_messages=True, edit_messages=True, delete_messages=True, invite_users=True,
                )
                result[str(cid)] = "ok"
            except Exception as exc:  # noqa: BLE001
                result[str(cid)] = f"failed: {exc}"
                progress.add_error(f"make bot admin in {cid}: {exc}")
                logger.error("ensure_bot_admin_failed", channel=cid, error=str(exc))
        return result

    async def _get_cover(self, client: TelegramClient, message: Message, job_dir: Path) -> Optional[str]:
        """The post's own image: photo, image document, or the video's thumbnail."""
        self._cover_error = None
        media = message.media
        attempts = []
        if isinstance(media, MessageMediaPhoto) or getattr(message, "photo", None):
            attempts.append(("photo", dict(file=str(job_dir / "cover"))))
        doc = getattr(media, "document", None) or getattr(message, "document", None)
        if doc is not None:
            if (getattr(doc, "mime_type", "") or "").startswith("image/"):
                attempts.append(("image_doc", dict(file=str(job_dir / "cover"))))
            attempts.append(("doc_thumb", dict(file=str(job_dir / "cover_thumb"), thumb=-1)))
        web = getattr(media, "webpage", None)
        if web is not None:
            if getattr(web, "photo", None):
                attempts.append(("web_photo", dict(target=web.photo, file=str(job_dir / "cover"))))
            wdoc = getattr(web, "document", None)
            if wdoc is not None and getattr(wdoc, "thumbs", None):
                attempts.append(("web_doc_thumb", dict(target=wdoc, file=str(job_dir / "cover_thumb"), thumb=-1)))
        for name, kw in attempts:
            try:
                target = kw.pop("target", message)
                try:
                    got = await client.download_media(target, **kw)
                except Exception as first:  # noqa: BLE001
                    if "file reference" not in str(first).lower() or target is not message:
                        raise
                    fresh = await client.get_messages(message.chat_id or message.peer_id, ids=message.id)
                    if not fresh:
                        raise
                    got = await client.download_media(fresh, **kw)
                if got:
                    return got
                self._cover_error = f"{name}: nothing downloaded"
            except Exception as exc:  # noqa: BLE001
                self._cover_error = f"{name}: {exc}"
                logger.warning("cover_download_failed", message_id=message.id, error=str(exc))
        if not attempts:
            self._cover_error = f"no image in message (media={type(media).__name__ if media else None})"
        return None

    async def _album_images(self, client, message: Message, source_channel_id: int, job_dir: Path) -> List[str]:
        """All photos of the album (same grouped_id) the message belongs to, in order."""
        paths: List[str] = []
        try:
            gid = getattr(message, "grouped_id", None)
            if not gid:
                return paths
            ids = [i for i in range(max(1, message.id - 10), message.id + 11)]
            near = await client.get_messages(source_channel_id, ids=ids)
            group = sorted((m for m in near if m and getattr(m, "grouped_id", None) == gid), key=lambda x: x.id)
            for n, m in enumerate(group):
                if isinstance(m.media, MessageMediaPhoto):
                    got = await client.download_media(m, file=str(job_dir / f"album_{message.id}_{n}"))
                    if got:
                        paths.append(got)
        except Exception as exc:  # noqa: BLE001
            logger.warning("album_failed", message_id=message.id, error=str(exc))
        return paths

    async def _cover_from_neighbours(self, client, message: Message, source_channel_id: int, job_dir: Path) -> List[str]:
        """The image(s) are sometimes separate messages just before/after the link post."""
        try:
            ids = [i for i in range(message.id - 3, message.id + 3) if i != message.id and i > 0]
            near = await client.get_messages(source_channel_id, ids=ids)
            for m in sorted((x for x in near if x), key=lambda x: abs(x.id - message.id)):
                if not isinstance(m.media, MessageMediaPhoto):
                    continue
                if self.extract_url_from_message(m):
                    continue  # that is another post's image
                if message.date and m.date and abs((message.date - m.date).total_seconds()) > 120:
                    continue
                if getattr(m, "grouped_id", None):
                    album = await self._album_images(client, m, source_channel_id, job_dir)
                    if album:
                        return album
                got = await client.download_media(m, file=str(job_dir / "cover_near"))
                return [got] if got else []
        except Exception as exc:  # noqa: BLE001
            logger.warning("cover_neighbour_failed", message_id=message.id, error=str(exc))
        return []

    async def _cover_from_storage(self, client, storage_channel_id: int, storage_ids: List[int], job_dir: Path) -> Optional[str]:
        """Last resort: a photo file or the video thumbnail of what was stored."""
        try:
            got = await client.get_messages(storage_channel_id, ids=list(storage_ids))
            for m in got:
                if not m or not m.media:
                    continue
                if isinstance(m.media, MessageMediaPhoto):
                    return await client.download_media(m, file=str(job_dir / "cover_storage"))
                doc = getattr(m.media, "document", None)
                if doc is not None and getattr(doc, "thumbs", None):
                    return await client.download_media(m, file=str(job_dir / "cover_storage_thumb"), thumb=-1)
        except Exception as exc:  # noqa: BLE001
            logger.warning("cover_storage_failed", error=str(exc))
        return None

    @staticmethod
    def _strip_urls(body: str, urls) -> str:
        """Remove the links from the text and tidy what is left (e.g. a lone '+' between two links)."""
        lines = []
        for ln in body.splitlines():
            had = any(u in ln for u in urls)
            for u in urls:
                ln = ln.replace(u, "")
            ln = re.sub(r"[ \t]{2,}", " ", ln).rstrip()
            if had:  # a link was here: drop separators it leaves behind ("A + B", "Link:")
                ln = re.sub(r"[\s+&,|/\-\u2013\u2022:]+$", "", ln)
                if not re.sub(r"[\s+&,|/\-\u2013\u2022:]", "", ln):
                    continue
            lines.append(ln)
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()

    def build_final_caption(self, caption: str, urls, new_links) -> str:
        """new_links: list of (new_link, n_files). One 'Download ... Click' line per link."""
        if isinstance(urls, str):
            urls = [urls]
        body = self.clean_caption(caption, None)
        body = self._strip_urls(body, urls)
        sup = get_settings().support_bot_username.lstrip("@")
        nums = ["1\ufe0f\u20e3", "2\ufe0f\u20e3", "3\ufe0f\u20e3", "4\ufe0f\u20e3", "5\ufe0f\u20e3"]
        lines = []
        for i, (link, n) in enumerate(new_links):
            pre = (nums[i] + " " if len(new_links) > 1 and i < len(nums) else "")
            lines.append(
                f'{pre}Download {n} File{"s" if n != 1 else ""} [ <a href="{link}">Click \u2714\ufe0f</a> ]'
            )
        tail = "\n".join(lines) + f'\n\n\u26a1\ufe0f Powered By: <a href="https://t.me/{sup}">@{sup}</a>'
        if len(body) > 700:  # trim before escaping so no HTML entity is cut in half
            body = body[:699].rstrip() + "\u2026"
        return self._fit_caption(html.escape(body), tail)

    @staticmethod
    def _fit_caption(body: str, link_line: str, limit: int = 1000) -> str:
        """Telegram caps captions at 1024 chars; always keep the new link."""
        tail = "\n\n" + link_line
        room = limit - len(tail)
        body = body.strip()
        if len(body) > room:
            body = body[: max(0, room - 1)].rstrip() + "…"
        return (body + tail) if body else link_line

    async def _handover_to_bot(
        self, client: TelegramClient, bot_name: str, storage_channel_id: int,
        storage_ids: List[int], link_id: int,
    ) -> None:
        """Forward stored videos from Storage to the delivery bot with the user account
        (server-side, no re-upload). The bot records each file_id as it arrives."""
        from app.core.database import AsyncSessionLocal

        async with AsyncSessionLocal() as s0:
            rows0 = (
                await s0.execute(select(MediaRecord).where(MediaRecord.generated_link_id == link_id))
            ).scalars().all()
            if rows0 and all(r.bot_file_id for r in rows0):
                return  # already handed over (resumed post): do not forward the files again

        entity = await client.get_entity(bot_name)
        if not getattr(self, "_bot_started", False):
            await client.send_message(entity, "/start")
            self._bot_started = True
        await client.forward_messages(entity, storage_ids, from_peer=storage_channel_id)

        # wait (max 90s) until the bot reported a file_id for every file
        for _ in range(45):
            await asyncio.sleep(2)
            async with AsyncSessionLocal() as s2:
                rows = (
                    await s2.execute(select(MediaRecord).where(MediaRecord.generated_link_id == link_id))
                ).scalars().all()
                if rows and all(r.bot_file_id for r in rows):
                    return
        logger.warning("handover_incomplete", link_id=link_id)

    async def process_source_message(
        self,
        session: AsyncSession,
        client: TelegramClient,
        message: Message,
        source_channel_id: int,
        processing_channel_id: int,
        storage_channel_id: int,
        final_channel_id: int,
    ) -> Optional[SourcePost]:
        """Process a single source message through the full pipeline."""
        from app.automation.media_handler import MediaHandler

        existing = await session.execute(
            select(SourcePost).where(
                SourcePost.channel_id == source_channel_id,
                SourcePost.message_id == message.id,
            )
        )
        post = existing.scalar_one_or_none()
        if post and post.status in ("completed", "skipped"):
            post._already_done = True
            return post

        # The message was read when the batch started; by now its photo's file reference can
        # have expired (FileReferenceExpired). Read it again so downloads use a fresh one.
        try:
            fresh = await client.get_messages(source_channel_id, ids=message.id)
            if fresh:
                message = fresh
        except Exception as exc:  # noqa: BLE001
            logger.warning("message_refresh_failed", message_id=message.id, error=str(exc))

        urls = self.extract_urls_from_message(message)
        url = urls[0] if urls else None
        caption = message.message or message.raw_text or ""

        if post is None:
            post = SourcePost(
                channel_id=source_channel_id,
                message_id=message.id,
                original_caption=caption,
                extracted_url="\n".join(urls) or None,
                cleaned_caption=self.clean_caption(caption, url),
                media_type=self._detect_media_type(message),
                media_count=1 if message.media else 0,
                status="pending",
            )
            session.add(post)
            await session.commit()

        if not urls:
            post.status = "skipped"
            post.error_message = "No extractable URL"
            await session.commit()
            return post

        handler = MediaHandler()
        job_dir = handler._job_dir(post.id)
        progress.update(post=f"#{message.id}", stage="processing", file=None, current=0, total=0, file_index=0, file_count=0)
        try:
            post.status = "processing"
            post.error_message = None
            await session.commit()

            # 1. Image of the source post (if any)
            images: List[str] = []
            if getattr(message, "grouped_id", None):
                images = await self._album_images(client, message, source_channel_id, job_dir)
            if not images:
                one = await self._get_cover(client, message, job_dir)
                images = [one] if one else []
            image_path = images[0] if images else None

            # A post showing one of the "skip" images (uploaded on the website) gets no links at all
            from app.services.image_match import match_skip_image

            hit = await match_skip_image(images)
            if hit:
                post.status = "skipped"
                post.error_message = f"Skipped: shows skip image {hit[1]}"
                await session.commit()
                progress.add_error(f"post #{message.id}: skipped (skip image {hit[1]})")
                logger.info("post_skipped_by_image", message_id=message.id, skip_image=hit[0])
                return post

            # 2. Processing channel: image + detected old link
            progress.update(stage="publishing_processing")
            if post.processing_channel_message_id is None:  # not again after a restart / retry
                proc_body = self.clean_caption(caption, None)
                proc_caption = self._fit_caption(self._strip_urls(proc_body, urls), "\n".join(urls))
                if images:
                    sent = await client.send_file(processing_channel_id, images if len(images) > 1 else images[0], caption=proc_caption)
                    sent = sent[0] if isinstance(sent, list) else sent
                else:
                    sent = await client.send_message(processing_channel_id, proc_caption)
                post.processing_channel_message_id = sent.id
                post.status = "published_processing"
                await session.commit()

            # 3-5. For EACH link of the post: download from the old bot, upload to Storage,
            #      create a collection link. A link already stored by an interrupted run is reused.
            bot_name = await self._delivery_bot_username()
            new_links: List[Tuple[str, int]] = []
            last_link = None
            for idx, one_url in enumerate(urls, start=1):
                tag = f"link {idx}/{len(urls)}" if len(urls) > 1 else ""
                link = (
                    await session.execute(
                        select(GeneratedLink).where(
                            GeneratedLink.source_post_id == post.id,
                            GeneratedLink.status == "active",
                            GeneratedLink.original_source_link == one_url,
                        ).order_by(GeneratedLink.id.desc())
                    )
                ).scalars().first()
                if link is None and len(urls) == 1:  # older posts stored a different url string
                    link = (
                        await session.execute(
                            select(GeneratedLink).where(
                                GeneratedLink.source_post_id == post.id, GeneratedLink.status == "active"
                            ).order_by(GeneratedLink.id.desc())
                        )
                    ).scalars().first()
                storage_ids = json.loads(link.final_channel_message_ids or "[]") if link is not None else []
                if link is None or not storage_ids:
                    link = None
                    progress.update(post=f"#{message.id} {tag}".strip())
                    files = await handler.resolve_bot_and_download(client, one_url, job_dir / f"media{idx}")
                    if not files:
                        raise ValueError(f"Old bot sent no media {tag}".strip())
                    max_bytes = self.settings.max_media_size_mb * 1024 * 1024
                    for f in files:
                        if f["file_size"] > max_bytes:
                            raise ValueError(f"{f['file_name']} exceeds {self.settings.max_media_size_mb} MB")
                    post.status = "downloaded"
                    post.media_count = len(files)
                    await session.commit()

                    storage_ids = await handler.upload_files_to_channel(client, storage_channel_id, files)
                    if not storage_ids:
                        raise ValueError("Upload to storage channel produced no messages")
                    post.status = "uploaded"
                    await session.commit()

                    link = await self.create_collection_link(
                        session, post, storage_ids, len(storage_ids), storage_channel_id, source_link=one_url
                    )
                    for rec_file, mid in zip(files, storage_ids):
                        session.add(
                            MediaRecord(
                                source_post_id=post.id,
                                generated_link_id=link.id,
                                final_channel_id=storage_channel_id,
                                final_message_id=mid,
                                file_type=rec_file["file_type"],
                                file_name=rec_file["file_name"],
                                mime_type=rec_file.get("mime_type"),
                                file_size=rec_file["file_size"],
                                status="uploaded",
                            )
                        )
                # hand the stored videos to the delivery bot (account forwards them,
                # bot keeps their file_ids). The bot never writes to any channel.
                progress.update(stage="handover_to_bot", file=None, current=0, total=0)
                await session.commit()
                await self._handover_to_bot(client, bot_name, storage_channel_id, storage_ids, link.id)
                new_links.append((f"https://t.me/{bot_name}?start={link.collection_id}", len(storage_ids)))
                last_link = link

            # 6. Final channel: image + NEW link
            progress.update(stage="publishing_final")
            # Only the post's OWN image is used. Never a video screenshot / thumbnail.
            # A channel can have its own custom image instead (set on the website).
            custom = await self._custom_image(source_channel_id, job_dir)
            if custom:
                images = [custom]
            image_path = images[0] if images else None
            logger.info("final_cover", message_id=message.id, has_image=bool(image_path))
            if not image_path:
                progress.add_error(f"post #{message.id}: no image found, posted link only ({getattr(self, '_cover_error', None)})")
            final_caption = self.build_final_caption(caption, urls, new_links)
            if images:
                # image(s) + new link in ONE post (an album keeps its caption)
                await client.send_file(
                    final_channel_id, images if len(images) > 1 else images[0],
                    caption=final_caption, parse_mode="html",
                )
            else:
                await client.send_message(final_channel_id, final_caption, link_preview=False, parse_mode="html")

            post.status = "completed"
            post.completed_at = datetime.now(timezone.utc)
            await session.commit()
            progress.update(posts_done=progress._state.get("posts_done", 0) + 1, stage="post_done")
            logger.info("source_post_done", message_id=message.id, links=len(new_links))
            return post

        except Exception as exc:  # noqa: BLE001
            post.status = "failed"
            post.error_message = str(exc)[:1000]
            post.retry_count += 1
            await session.commit()
            progress.update(posts_failed=progress._state.get("posts_failed", 0) + 1)
            progress.add_error(f"post #{message.id}: {exc}")
            logger.error("process_failed", message_id=message.id, error=str(exc))
            return post
        finally:
            handler.cleanup_job(post.id)

    async def _custom_image(self, source_channel_id: int, job_dir: Path) -> Optional[str]:
        """The image uploaded on the website for this source channel (written to a temp file)."""
        from app.core.database import AsyncSessionLocal
        from app.models.channel import TelegramChannel

        async with AsyncSessionLocal() as s:
            row = (
                await s.execute(
                    select(TelegramChannel).where(
                        TelegramChannel.channel_type == "source",
                        TelegramChannel.telegram_id == source_channel_id,
                    )
                )
            ).scalars().first()
            data, ext = (row.custom_image, row.custom_image_ext) if row else (None, None)
        if not data:
            return None
        path = job_dir / f"custom_channel_image.{ext or 'jpg'}"
        path.write_bytes(data)
        return str(path)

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
        storage_channel_id: Optional[int] = None,
        source_link: Optional[str] = None,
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
            original_source_link=source_link or source_post.extracted_url,
            storage_channel_id=storage_channel_id,
            final_channel_message_ids=json.dumps(final_message_ids),
            file_count=file_count,
            status="active",
        )
        session.add(link)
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
        storage_channel_id: int,
        final_channel_id: int,
        limit: Optional[int] = 50,
        only_new: bool = False,
        make_admin: bool = True,
        reset: bool = True,
    ) -> Dict[str, Any]:
        """Process source messages oldest-first.

        only_new=True (watch mode): start after the newest finished post and also
        retry posts that failed (max 3 tries) – so a quiet channel costs one cheap query.
        """
        from sqlalchemy import func

        async with _RUN_LOCK:  # never two runs at the same time
            return await self._run_batch_locked(
                session, source_channel_id, processing_channel_id, storage_channel_id,
                final_channel_id, limit, only_new, make_admin, reset,
            )

    async def _run_batch_locked(
        self, session, source_channel_id, processing_channel_id, storage_channel_id,
        final_channel_id, limit, only_new, make_admin, reset,
    ) -> Dict[str, Any]:
        from sqlalchemy import func

        self._running = True
        if reset:
            progress.reset(limit or 0)
        client = await self.client_manager.ensure_connected(session)

        if make_admin:
            progress.update(stage="making_bot_admin")
            await self.ensure_bot_admin(client, [processing_channel_id, storage_channel_id, final_channel_id])

        processed = success = failed = 0

        try:
            messages: List[Message] = []
            from app.models.channel import TelegramChannel

            start_date = (
                await session.execute(
                    select(TelegramChannel.start_date).where(
                        TelegramChannel.channel_type == "source",
                        TelegramChannel.telegram_id == source_channel_id,
                    )
                )
            ).scalars().first()
            if only_new:
                max_done = (
                    await session.execute(
                        select(func.max(SourcePost.message_id)).where(
                            SourcePost.channel_id == source_channel_id,
                            SourcePost.status.in_(("completed", "skipped")),
                        )
                    )
                ).scalar() or 0
                retry_ids = (
                    await session.execute(
                        select(SourcePost.message_id).where(
                            SourcePost.channel_id == source_channel_id,
                            SourcePost.status == "failed",
                            SourcePost.retry_count < 3,
                        )
                    )
                ).scalars().all()
                if retry_ids:
                    got = await client.get_messages(source_channel_id, ids=list(retry_ids))
                    messages.extend(m for m in got if m)
                # posts that are already done (even from before this channel was removed and
                # added again) are never touched again; start_date skips everything older
                async for m in client.iter_messages(
                    source_channel_id, reverse=True, min_id=max_done, limit=None, offset_date=start_date
                ):
                    messages.append(m)
                # a failed post can be in both lists: process every post once
                messages = list({m.id: m for m in messages}.values())
                messages.sort(key=lambda m: m.id)
                progress.update(posts_total=progress._state.get("posts_done", 0) + progress._state.get("posts_failed", 0) + len(messages))
            else:
                async for m in client.iter_messages(
                    source_channel_id, reverse=True, limit=limit, offset_date=start_date
                ):
                    messages.append(m)

            for message in messages:
                if not self._running:
                    break
                while self._paused:
                    await asyncio.sleep(1)
                if not message.media and not (message.message or message.raw_text) and not message.reply_markup:
                    continue

                post = await self.process_source_message(
                    session, client, message,
                    source_channel_id, processing_channel_id, storage_channel_id, final_channel_id,
                )
                await session.commit()
                if post is None or getattr(post, "_already_done", False):
                    continue
                processed += 1
                if post.status == "completed":
                    success += 1
                elif post.status == "failed":
                    failed += 1
                await asyncio.sleep(0.5)  # polite rate limit
        finally:
            self._running = False
            progress.update(stage="finished")

        return {"processed": processed, "success": success, "failed": failed}
