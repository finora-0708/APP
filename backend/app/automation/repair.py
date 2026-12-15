"""Repair Final-channel posts whose image is wrong or missing.

Wrong = a video screenshot / thumbnail was used, or the source post's own image was not sent.
Dry run by default: lists what would change. apply=True edits or re-posts.
"""

from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from sqlalchemy import select
from telethon.tl.types import MessageMediaPhoto

from app.automation.pipeline import AutomationPipeline
from app.core.database import AsyncSessionLocal
from app.core.logging import get_logger
from app.models.channel import TelegramChannel
from app.models.generated_link import GeneratedLink
from app.models.source_post import SourcePost
from app.telegram.client_manager import TelegramClientManager

logger = get_logger(__name__)
state: Dict[str, Any] = {"running": False, "apply": False, "done": 0, "total": 0, "items": [], "error": None}
_ID = re.compile(r"[?&]start=([A-Za-z0-9_\-]+)")


def _max_area(photo) -> int:
    best = 0
    for sz in getattr(photo, "sizes", None) or []:
        w, h = getattr(sz, "w", 0) or 0, getattr(sz, "h", 0) or 0
        best = max(best, w * h)
    return best


def _collection_ids(m) -> List[str]:
    out = []
    for e in m.entities or []:
        url = getattr(e, "url", None)
        if url:
            out += _ID.findall(url)
    return out


async def run_repair(apply: bool) -> None:
    if state["running"]:
        return
    state.update(running=True, apply=apply, done=0, total=0, items=[], error=None)
    try:
        async with AsyncSessionLocal() as session:
            chans = {
                c.channel_type: c.telegram_id
                for c in (await session.execute(select(TelegramChannel).where(TelegramChannel.is_active == True))).scalars()  # noqa: E712
            }
            fin = chans.get("final")
            custom_channels = {
                c.telegram_id
                for c in (
                    await session.execute(select(TelegramChannel).where(TelegramChannel.channel_type == "source"))
                ).scalars()
                if c.custom_image
            }
            client = await TelegramClientManager().ensure_connected(session)
            pipe = AutomationPipeline()
            bot_name = await pipe._delivery_bot_username()

            # Final channel: collection id -> its message(s)
            finals: Dict[str, List[Any]] = {}
            groups: Dict[int, List[Any]] = {}
            async for m in client.iter_messages(fin, limit=4000):
                if getattr(m, "grouped_id", None):
                    groups.setdefault(m.grouped_id, []).append(m)
            async for m in client.iter_messages(fin, limit=4000):
                for cid in _collection_ids(m):
                    finals[cid] = groups[m.grouped_id] if getattr(m, "grouped_id", None) else [m]

            pairs = (
                await session.execute(
                    select(SourcePost, GeneratedLink)
                    .join(GeneratedLink, GeneratedLink.source_post_id == SourcePost.id)
                    .where(SourcePost.status == "completed", GeneratedLink.status == "active")
                    .order_by(SourcePost.channel_id, SourcePost.message_id, GeneratedLink.id)
                )
            ).all()
            by_post: Dict[int, Any] = {}
            for post, link in pairs:
                by_post.setdefault(post.id, (post, []))[1].append(link)
            rows = list(by_post.values())
            state["total"] = len(rows)
            for post, plinks in rows:
                link = plinks[0]
                src = post.channel_id
                state["done"] += 1
                item = {"post": post.message_id, "action": "ok", "note": ""}
                try:
                    if post.channel_id in custom_channels:
                        item.update(action="ok", note="channel uses a custom image")
                        state["items"].append(item)
                        continue
                    fmsgs = next((finals[l.collection_id] for l in plinks if l.collection_id in finals), None)
                    if not fmsgs:
                        item.update(action="skip", note="final post not found")
                        state["items"].append(item)
                        continue
                    smsg = await client.get_messages(src, ids=post.message_id)
                    with tempfile.TemporaryDirectory() as td:
                        job = Path(td)
                        images: List[str] = []
                        if smsg and getattr(smsg, "grouped_id", None):
                            images = await pipe._album_images(client, smsg, src, job)
                        if smsg and not images:
                            one = await pipe._get_cover(client, smsg, job)
                            images = [one] if one else []
                        fphotos = [m for m in fmsgs if isinstance(m.media, MessageMediaPhoto)]
                        caption = pipe.build_final_caption(
                            post.original_caption or "",
                            [u for u in (post.extracted_url or "").split("\n") if u],
                            [(f"https://t.me/{bot_name}?start={l.collection_id}", l.file_count or 1) for l in plinks],
                        )
                        # decide
                        if not images:
                            if fphotos:
                                item.update(action="remove_wrong_image", note="source has no image; final used a screenshot")
                            else:
                                item.update(action="ok", note="source has no image")
                        else:
                            src_area = _max_area(getattr(smsg, "photo", None)) if len(images) == 1 and smsg else 0
                            f_area = _max_area(fphotos[0].photo) if len(fphotos) == 1 else 0
                            if not fphotos:
                                item.update(action="add_image", note="final has no image")
                            elif len(fphotos) != len(images):
                                item.update(action="replace", note=f"{len(fphotos)} image(s) vs {len(images)} in source")
                            elif len(images) == 1 and src_area and f_area and f_area < src_area * 0.5:
                                item.update(action="replace", note="final image is much smaller (screenshot)")
                        if apply and item["action"] != "ok" and item["action"] != "skip":
                            if (
                                item["action"] == "replace" and len(images) == 1 and len(fmsgs) == 1
                            ):
                                await client.edit_message(fin, fmsgs[0].id, caption, file=images[0], parse_mode="html")
                            else:
                                await client.delete_messages(fin, [m.id for m in fmsgs])
                                if images:
                                    await client.send_file(
                                        fin, images if len(images) > 1 else images[0],
                                        caption=caption, parse_mode="html",
                                    )
                                else:
                                    await client.send_message(fin, caption, link_preview=False, parse_mode="html")
                            item["applied"] = True
                            await asyncio.sleep(2)
                except Exception as exc:  # noqa: BLE001
                    item.update(action="error", note=str(exc)[:200])
                state["items"].append(item)
    except Exception as exc:  # noqa: BLE001
        state["error"] = str(exc)
        logger.error("repair_failed", error=str(exc))
    finally:
        state["running"] = False
