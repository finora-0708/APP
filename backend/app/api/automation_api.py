"""Automation control API + channel selection from connected account."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.logging import get_logger
from app.models.channel import TelegramChannel
from app.telegram import TelegramClientManager

logger = get_logger(__name__)
router = APIRouter()
_client_manager = None

def _cm():
    global _client_manager
    if _client_manager is None:
        _client_manager = TelegramClientManager()
    return _client_manager


class RunBatchBody(BaseModel):
    source_channel_id: int | None = None
    processing_channel_id: int | None = None
    storage_channel_id: int | None = None
    final_channel_id: int | None = None
    limit: int = 20


class ExtraSource(BaseModel):
    id: int
    title: str | None = None
    username: str | None = None
    start_date: str | None = None  # YYYY-MM-DD: only posts from this day on


class ChannelSelectBody(BaseModel):
    extra_sources: List[ExtraSource] = []  # more source channels besides source_channel_id
    source_channel_id: int = Field(..., description="Telegram channel/group id for source")
    processing_channel_id: int = Field(..., description="Processing channel id")
    storage_channel_id: int = Field(..., description="Storage channel id (downloaded videos)")
    final_channel_id: int = Field(..., description="Final media channel id")
    source_title: str | None = None
    source_start_date: str | None = None
    processing_title: str | None = None
    storage_title: str | None = None
    final_title: str | None = None
    source_username: str | None = None
    processing_username: str | None = None
    storage_username: str | None = None
    final_username: str | None = None


_batch_state: Dict[str, Any] = {"running": False, "last": None}


async def _run_batch_inline(src, proc, stor, fin, limit):
    from app.automation.pipeline import AutomationPipeline
    from app.core.database import AsyncSessionLocal

    _batch_state.update(running=True, last=None)
    try:
        async with AsyncSessionLocal() as session:
            result = await AutomationPipeline().run_batch(session, src, proc, stor, fin, limit=limit)
            await session.commit()
        try:
            from app.database_sync import DatabaseSyncService

            if get_settings().github_token:
                async with AsyncSessionLocal() as session:
                    await DatabaseSyncService().sync_now(session, reason="batch_done")
                    await session.commit()
                result["github_sync"] = "ok"
        except Exception as e:  # noqa: BLE001
            logger.error("github_sync_after_batch_failed", error=str(e))
            result["github_sync"] = f"failed: {e}"
        _batch_state["last"] = result
    except Exception as e:  # noqa: BLE001
        logger.error("batch_failed", error=str(e))
        _batch_state["last"] = {"error": str(e)}
    finally:
        _batch_state["running"] = False


@router.get("/batch-status")
async def batch_status():
    from app.automation import progress

    from app.automation import watcher

    return {**_batch_state, "progress": progress.snapshot(), "watch": dict(watcher.state)}


@router.post("/run-batch")
async def run_batch(body: RunBatchBody, db: AsyncSession = Depends(get_db)):
    import asyncio

    settings = get_settings()
    result = await db.execute(select(TelegramChannel).where(TelegramChannel.is_active == True))  # noqa: E712
    by_type = {c.channel_type: c.telegram_id for c in result.scalars().all()}
    src = body.source_channel_id or by_type.get("source") or settings.source_channel_id
    proc = body.processing_channel_id or by_type.get("processing") or settings.processing_channel_id
    stor = body.storage_channel_id or by_type.get("storage")
    fin = body.final_channel_id or by_type.get("final") or settings.final_channel_id
    if not all([src, proc, stor, fin]):
        raise HTTPException(400, "Select Source, Processing, Storage and Final channels first")
    from app.automation import watcher

    if _batch_state["running"] or watcher.is_running():
        raise HTTPException(409, "Auto mode / a batch is already running")
    # Runs inside this service (no separate worker / Redis needed)
    asyncio.create_task(_run_batch_inline(int(src), int(proc), int(stor), int(fin), body.limit))
    return {"status": "started"}


@router.get("/channels")
async def get_configured_channels(db: AsyncSession = Depends(get_db)):
    """Currently saved Source / Processing / Final channels."""
    result = await db.execute(select(TelegramChannel))
    rows = list(result.scalars().all())
    out: Dict[str, Any] = {"source": None, "sources": [], "processing": None, "storage": None, "final": None}
    for c in sorted(rows, key=lambda r: r.id):
        item = {
            "telegram_id": c.telegram_id,
            "title": c.title,
            "username": c.username,
            "is_active": c.is_active,
            "start_date": c.start_date.date().isoformat() if c.start_date else None,
            "has_image": bool(c.custom_image),
        }
        if c.channel_type == "source":
            out["sources"].append(item)
            out["source"] = out["source"] or item
        else:
            out[c.channel_type] = item
    return out


@router.get("/dialogs")
async def list_account_dialogs(db: AsyncSession = Depends(get_db)):
    """
    List channels / supergroups / groups visible to the connected Telethon user account.
    Used in admin UI to pick Source, Processing, Final channels.
    """
    try:
        client = await _cm().ensure_connected(db)
    except Exception as e:
        raise HTTPException(
            400,
            f"Telegram account not connected. Connect it first on Telegram Account page. ({e})",
        )

    dialogs: List[Dict[str, Any]] = []
    try:
        async for d in client.iter_dialogs():
            entity = d.entity
            # channels, supergroups, groups
            is_channel = getattr(entity, "broadcast", False) or getattr(entity, "megagroup", False)
            is_group = d.is_group
            if not (d.is_channel or is_group or is_channel):
                continue
            dialogs.append(
                {
                    "id": d.id,
                    "title": d.title or getattr(entity, "title", None) or str(d.id),
                    "username": getattr(entity, "username", None),
                    "is_channel": bool(d.is_channel or is_channel),
                    "is_group": bool(is_group),
                    "is_megagroup": bool(getattr(entity, "megagroup", False)),
                    "participants_count": getattr(entity, "participants_count", None),
                }
            )
    except Exception as e:
        logger.error("list_dialogs_failed", error=str(e))
        raise HTTPException(500, f"Failed to list dialogs: {e}")

    # Sort by title
    dialogs.sort(key=lambda x: (x.get("title") or "").lower())
    return {"count": len(dialogs), "dialogs": dialogs}


@router.post("/channels")
async def save_channels(body: ChannelSelectBody, db: AsyncSession = Depends(get_db)):
    """Save Source / Processing / Final channel selection into DB."""
    mapping = [
        ("source", body.source_channel_id, body.source_title, body.source_username),
        ("processing", body.processing_channel_id, body.processing_title, body.processing_username),
        ("storage", body.storage_channel_id, body.storage_title, body.storage_username),
        ("final", body.final_channel_id, body.final_title, body.final_username),
    ]

    # all source channels: the main one plus the extra ones
    wanted = [(body.source_channel_id, body.source_title, body.source_username, body.source_start_date)] + [
        (x.id, x.title, x.username, x.start_date) for x in body.extra_sources if x.id != body.source_channel_id
    ]
    old = (await db.execute(select(TelegramChannel).where(TelegramChannel.channel_type == "source"))).scalars().all()
    by_tid = {c.telegram_id: c for c in old}
    for tid, title, username, sdate in wanted:
        row = by_tid.pop(tid, None)
        if row is None:
            row = TelegramChannel(channel_type="source", telegram_id=tid)
            db.add(row)
        row.title, row.username, row.is_active = title, username, True
        try:
            row.start_date = (
                datetime.strptime(sdate, "%Y-%m-%d").replace(tzinfo=timezone.utc) if sdate else None
            )
        except ValueError:
            raise HTTPException(400, f"Bad date '{sdate}', use YYYY-MM-DD")
    for gone in by_tid.values():
        await db.delete(gone)
    mapping = [m for m in mapping if m[0] != "source"]

    for channel_type, tid, title, username in mapping:
        result = await db.execute(
            select(TelegramChannel).where(TelegramChannel.channel_type == channel_type)
        )
        row = result.scalar_one_or_none()
        if row is None:
            row = TelegramChannel(channel_type=channel_type, telegram_id=tid)
            db.add(row)
        row.telegram_id = tid
        row.title = title
        row.username = username
        row.is_active = True

    await db.flush()
    return {
        "ok": True,
        "source": body.source_channel_id,
        "sources": [w[0] for w in wanted],
        "processing": body.processing_channel_id,
        "storage": body.storage_channel_id,
        "final": body.final_channel_id,
    }


@router.get("/check-storage")
async def check_storage(db: AsyncSession = Depends(get_db)):
    """Can the delivery bot read the Storage channel? (needed to send videos to users)"""
    from telegram import Bot

    settings = get_settings()
    row = (
        await db.execute(select(TelegramChannel).where(TelegramChannel.channel_type == "storage"))
    ).scalar_one_or_none()
    if not row:
        return {"ok": False, "reason": "Storage channel not selected"}
    if not settings.delivery_bot_token:
        return {"ok": False, "reason": "DELIVERY_BOT_TOKEN not set"}
    bot = Bot(settings.delivery_bot_token)
    try:
        me = await bot.get_me()
        member = await bot.get_chat_member(row.telegram_id, me.id)
        ok = member.status in ("administrator", "creator")
        return {
            "ok": ok,
            "bot": me.username,
            "status": member.status,
            "reason": None if ok else f"@{me.username} is {member.status}; make it ADMIN of the Storage channel",
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"Bot cannot access Storage channel: {e}. Add the bot as ADMIN there."}


@router.post("/make-bot-admin")
async def make_bot_admin(db: AsyncSession = Depends(get_db)):
    """Make the delivery bot admin in Processing, Storage and Final (not Source)."""
    from app.automation.pipeline import AutomationPipeline

    rows = (await db.execute(select(TelegramChannel).where(TelegramChannel.is_active == True))).scalars().all()  # noqa: E712
    ids = [c.telegram_id for c in rows if c.channel_type in ("processing", "storage", "final")]
    if not ids:
        raise HTTPException(400, "Select and save channels first")
    try:
        client = await _cm().ensure_connected(db)
    except Exception as e:
        raise HTTPException(400, f"Telegram account not connected: {e}")
    return await AutomationPipeline().ensure_bot_admin(client, ids)


class ForceJoinBody(BaseModel):
    link: str = Field(..., description="t.me link, @username or channel link")
    chat_id: str | None = Field(None, description="Numeric id (-100...) - needed for private invite links")
    title: str | None = None


def _parse_join(link: str, chat_id: str | None):
    import re

    link = link.strip()
    if chat_id and re.fullmatch(r"-?\d+", chat_id.strip()):
        ref = chat_id.strip()
    else:
        m = re.search(r"(?:t\.me/|telegram\.me/)([A-Za-z][A-Za-z0-9_]{3,})/?$", link) or re.fullmatch(
            r"@?([A-Za-z][A-Za-z0-9_]{3,})", link
        )
        ref = "@" + m.group(1) if m else None
    if link.startswith("@"):
        link = "https://t.me/" + link[1:]
    elif not link.startswith("http"):
        link = "https://t.me/" + link.lstrip("/")
    return link, ref


def _ref(chat_ref: str):
    import re

    return int(chat_ref) if re.fullmatch(r"-?\d+", chat_ref) else chat_ref


async def _bot_admin_status(chat_ref: Optional[str]) -> Dict[str, Any]:
    """Is the delivery bot an admin of this channel? (needed to verify memberships)"""
    from telegram import Bot

    if not chat_ref:
        return {"bot_admin": None, "bot_status": None, "bot_error": "Channel ID needed to check"}
    token = get_settings().delivery_bot_token
    if not token:
        return {"bot_admin": False, "bot_status": None, "bot_error": "DELIVERY_BOT_TOKEN not set"}
    try:
        bot = Bot(token)
        me = await bot.get_me()
        m = await bot.get_chat_member(_ref(chat_ref), me.id)
        return {"bot_admin": m.status in ("administrator", "creator"), "bot_status": m.status, "bot_error": None}
    except Exception as e:  # noqa: BLE001
        return {"bot_admin": False, "bot_status": None, "bot_error": str(e)[:160]}


async def _make_bot_admin(db: AsyncSession, refs: List[str]) -> Dict[str, str]:
    from app.automation.pipeline import AutomationPipeline

    try:
        client = await _cm().ensure_connected(db)
    except Exception as e:  # noqa: BLE001
        return {r: f"Telegram account not connected: {e}" for r in refs}
    return await AutomationPipeline().ensure_bot_admin(client, [_ref(r) for r in refs])


@router.get("/force-join")
async def list_force_join(db: AsyncSession = Depends(get_db)):
    from app.models.force_join import ForceJoinChannel

    rows = (await db.execute(select(ForceJoinChannel).order_by(ForceJoinChannel.id))).scalars().all()
    out = []
    for r in rows:
        out.append(
            {"id": r.id, "link": r.link, "chat_ref": r.chat_ref, "title": r.title,
             "verifiable": bool(r.chat_ref), **(await _bot_admin_status(r.chat_ref))}
        )
    return out


@router.post("/force-join")
async def add_force_join(body: ForceJoinBody, db: AsyncSession = Depends(get_db)):
    from app.models.force_join import ForceJoinChannel

    link, ref = _parse_join(body.link, body.chat_id)
    if not link or len(link) < 8:
        raise HTTPException(400, "Please enter a valid channel link")
    db.add(ForceJoinChannel(link=link, chat_ref=ref, title=(body.title or "").strip() or None))
    await db.flush()
    status = await _bot_admin_status(ref)
    made = None
    if ref and not status["bot_admin"]:
        # try to promote the bot with the connected account, then re-check
        made = (await _make_bot_admin(db, [ref])).get(ref)
        status = await _bot_admin_status(ref)
    return {"ok": True, "verifiable": bool(ref), **status, "make_admin_result": made}


@router.post("/force-join/make-admin")
async def force_join_make_admin(db: AsyncSession = Depends(get_db)):
    """Make the delivery bot admin in every required channel (via the connected account)."""
    from app.models.force_join import ForceJoinChannel

    rows = (await db.execute(select(ForceJoinChannel))).scalars().all()
    refs = [r.chat_ref for r in rows if r.chat_ref]
    if not refs:
        return {"results": {}}
    return {"results": await _make_bot_admin(db, refs)}


@router.delete("/force-join/{item_id}")
async def delete_force_join(item_id: int, db: AsyncSession = Depends(get_db)):
    from app.models.force_join import ForceJoinChannel

    row = await db.get(ForceJoinChannel, item_id)
    if row:
        await db.delete(row)
    return {"ok": True}


@router.post("/watch/start")
async def watch_start():
    from app.automation import watcher

    await watcher.start()
    return dict(watcher.state)


@router.post("/watch/stop")
async def watch_stop():
    from app.automation import watcher

    await watcher.stop()
    return dict(watcher.state)


@router.get("/links")
async def list_links(limit: int = 100, db: AsyncSession = Depends(get_db)):
    """Generated links: which source post each one came from."""
    from app.models.generated_link import GeneratedLink
    from app.models.source_post import SourcePost

    rows = (
        await db.execute(
            select(GeneratedLink, SourcePost)
            .join(SourcePost, SourcePost.id == GeneratedLink.source_post_id)
            .order_by(GeneratedLink.id.desc())
            .limit(min(limit, 500))
        )
    ).all()
    bot = None
    try:
        from app.automation.pipeline import AutomationPipeline

        bot = await AutomationPipeline()._delivery_bot_username()
    except Exception:  # noqa: BLE001
        pass
    out = []
    for link, post in rows:
        text = (post.original_caption or "").strip().splitlines()
        out.append(
            {
                "collection_id": link.collection_id,
                "new_link": f"https://t.me/{bot}?start={link.collection_id}" if bot else None,
                "old_link": post.extracted_url,
                "source_message_id": post.message_id,
                "title": text[0][:80] if text else "",
                "files": link.file_count,
                "status": link.status,
                "post_status": post.status,
                "created_at": link.created_at.isoformat() if link.created_at else None,
            }
        )
    return {"count": len(out), "links": out}


@router.get("/debug-post/{message_id}")
async def debug_post(message_id: int, db: AsyncSession = Depends(get_db)):
    """What does a source post (and its neighbours) look like? Used to find why no image is found."""
    row = (
        await db.execute(select(TelegramChannel).where(TelegramChannel.channel_type == "source").order_by(TelegramChannel.id))
    ).scalars().first()
    if not row:
        raise HTTPException(400, "Source channel not selected")
    client = await _cm().ensure_connected(db)
    out = []
    ids = list(range(max(1, message_id - 4), message_id + 5))
    for m in await client.get_messages(row.telegram_id, ids=ids):
        if not m:
            continue
        media = m.media
        out.append({
            "id": m.id,
            "date": m.date.isoformat() if m.date else None,
            "media": type(media).__name__ if media else None,
            "webpage_has_photo": bool(getattr(getattr(media, "webpage", None), "photo", None)),
            "doc_mime": getattr(getattr(media, "document", None), "mime_type", None),
            "has_thumbs": bool(getattr(getattr(media, "document", None), "thumbs", None)),
            "grouped_id": getattr(m, "grouped_id", None),
            "text": (m.message or "")[:120],
            "buttons": bool(m.reply_markup),
            "noforwards": bool(getattr(m, "noforwards", False)),
        })
    return out
@router.post("/repair-images")
async def repair_images(apply: bool = False):
    """Check every finished post's Final image against the source. apply=false only lists changes."""
    import asyncio

    from app.automation import repair

    if repair.state["running"]:
        raise HTTPException(409, "Repair is already running")
    asyncio.create_task(repair.run_repair(apply))
    return {"status": "started", "apply": apply}


@router.get("/repair-status")
async def repair_status():
    from app.automation import repair

    s = dict(repair.state)
    s["summary"] = {}
    for i in s["items"]:
        s["summary"][i["action"]] = s["summary"].get(i["action"], 0) + 1
    s["items"] = [i for i in s["items"] if i["action"] != "ok"]
    return s


# ------------------------------------------------------------------ per-channel custom image
MAX_IMAGE_BYTES = 5 * 1024 * 1024


async def _source_row(db: AsyncSession, telegram_id: int) -> TelegramChannel:
    row = (
        await db.execute(
            select(TelegramChannel).where(
                TelegramChannel.channel_type == "source", TelegramChannel.telegram_id == telegram_id
            )
        )
    ).scalars().first()
    if not row:
        raise HTTPException(404, "Save this source channel first")
    return row


@router.post("/source-image/{telegram_id}")
async def upload_source_image(telegram_id: int, file: UploadFile = File(...), db: AsyncSession = Depends(get_db)):
    """Image that replaces the post image in the Final post of this source channel."""
    row = await _source_row(db, telegram_id)
    data = await file.read()
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(400, "Image must be under 5 MB")
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in ("jpg", "jpeg", "png", "webp"):
        raise HTTPException(400, "Use a JPG, PNG or WEBP image")
    row.custom_image, row.custom_image_ext = data, ext
    return {"ok": True}


@router.get("/source-image/{telegram_id}")
async def get_source_image(telegram_id: int, db: AsyncSession = Depends(get_db)):
    from fastapi.responses import Response

    row = await _source_row(db, telegram_id)
    if not row.custom_image:
        raise HTTPException(404, "No image")
    mime = "image/png" if row.custom_image_ext == "png" else "image/webp" if row.custom_image_ext == "webp" else "image/jpeg"
    return Response(row.custom_image, media_type=mime)


@router.delete("/source-image/{telegram_id}")
async def delete_source_image(telegram_id: int, db: AsyncSession = Depends(get_db)):
    row = await _source_row(db, telegram_id)
    row.custom_image = None
    row.custom_image_ext = None
    return {"ok": True}


# ------------------------------------------------------------------ skip images
@router.get("/skip-images")
async def list_skip_images(db: AsyncSession = Depends(get_db)):
    from app.models.skip_image import SkipImage

    rows = (await db.execute(select(SkipImage).order_by(SkipImage.id))).scalars().all()
    return [{"id": r.id, "name": r.name} for r in rows]


@router.post("/skip-images")
async def add_skip_image(name: str = "", file: UploadFile = File(...), db: AsyncSession = Depends(get_db)):
    """Posts whose image looks like this one are skipped: no links are made for them."""
    from app.models.skip_image import SkipImage
    from app.services import image_match

    data = await file.read()
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(400, "Image must be under 5 MB")
    try:
        h = image_match.hash_bytes(data)
        thumb = image_match.thumb_bytes(data)
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "This file is not a readable image")
    row = SkipImage(name=(name or file.filename or "").strip()[:120] or None, phash=f"{h:016x}", thumb=thumb)
    db.add(row)
    await db.flush()
    return {"id": row.id, "name": row.name}


@router.get("/skip-images/{image_id}/thumb")
async def skip_image_thumb(image_id: int, db: AsyncSession = Depends(get_db)):
    from fastapi.responses import Response

    from app.models.skip_image import SkipImage

    row = await db.get(SkipImage, image_id)
    if not row or not row.thumb:
        raise HTTPException(404, "No image")
    return Response(row.thumb, media_type="image/jpeg")


@router.delete("/skip-images/{image_id}")
async def delete_skip_image(image_id: int, db: AsyncSession = Depends(get_db)):
    from app.models.skip_image import SkipImage

    row = await db.get(SkipImage, image_id)
    if row:
        await db.delete(row)
    return {"ok": True}
