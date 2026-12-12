"""User-facing Delivery Bot.

/start <collection_id> -> copies the stored videos from the Storage channel to
the user. The bot must be an admin of the Storage channel.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.logging import get_logger
from app.models.delivery_log import DeliveryLog
from app.models.generated_link import GeneratedLink
from app.models.media_record import MediaRecord
from app.models.telegram_account import TelegramAccount
from app.services.subscription_service import SubscriptionService
from app.services.user_service import UserService

logger = get_logger(__name__)
settings = get_settings()


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tg = update.effective_user
    msg = update.effective_message
    if not tg or not msg:
        return
    payload = context.args[0] if context.args else None
    if not payload:
        await msg.reply_text("Welcome! Open a link from the channel to get your videos.")
        return

    async with AsyncSessionLocal() as session:
        user = await UserService().get_or_create(
            session, tg.id, tg.username, tg.first_name, tg.last_name, tg.language_code
        )
        res = await session.execute(
            select(GeneratedLink).where(
                GeneratedLink.collection_id == payload, GeneratedLink.status == "active"
            )
        )
        link = res.scalar_one_or_none()
        if link is None or not link.storage_channel_id:
            await msg.reply_text("This link is invalid or expired.")
            await session.commit()
            return

        subs = SubscriptionService()
        access = await subs.user_can_execute(session, user)
        log = DeliveryLog(user_id=user.id, generated_link_id=link.id, collection_id=payload)
        session.add(log)
        if not access["allowed"]:
            log.status = "no_access"
            await session.commit()
            await msg.reply_text("Free limit finished. Please buy a plan to continue.")
            return

        records = (
            await session.execute(
                select(MediaRecord)
                .where(MediaRecord.generated_link_id == link.id)
                .order_by(MediaRecord.final_message_id)
            )
        ).scalars().all()
        sent = failed = 0
        last_error = ""
        for rec in records:
            try:
                if rec.bot_file_id:
                    # preferred: bot's own file_id -> bot needs no access to any channel
                    if rec.bot_file_type == "video":
                        await context.bot.send_video(msg.chat_id, rec.bot_file_id, supports_streaming=True)
                    elif rec.bot_file_type == "photo":
                        await context.bot.send_photo(msg.chat_id, rec.bot_file_id)
                    else:
                        await context.bot.send_document(msg.chat_id, rec.bot_file_id)
                else:
                    # old links without file_id: copy from Storage (needs bot access there)
                    await context.bot.copy_message(
                        chat_id=msg.chat_id,
                        from_chat_id=link.storage_channel_id,
                        message_id=rec.final_message_id,
                    )
                sent += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                last_error = f"{type(exc).__name__}: {exc}"
                logger.error("delivery_send_failed", error=last_error, record=rec.id)

        if last_error:
            log.error_message = last_error[:500]

        log.files_sent, log.files_failed = sent, failed
        log.status = "completed" if sent and not failed else ("failed" if not sent else "in_progress")
        log.completed_at = datetime.now(timezone.utc)
        if sent:
            log.used_free_execution = bool(access.get("free"))
            log.used_subscription = not access.get("free")
            await subs.consume_execution(session, user, bool(access.get("free")), access.get("subscription"))
        await session.commit()
        if not sent:
            await msg.reply_text("Could not send the files right now. Try again later.")
            # Tell the admins the real reason (usually: bot is not admin of the Storage channel)
            for admin_id in settings.admin_ids:
                try:
                    await context.bot.send_message(
                        admin_id,
                        f"Delivery failed for link {payload} (storage {link.storage_channel_id}).\n"
                        f"Reason: {last_error}\n"
                        "Old link without bot file? Run the batch again for this post (the account hands videos to the bot).",
                    )
                except Exception:  # noqa: BLE001
                    pass


async def _allowed_uploader_ids() -> set:
    ids = set(settings.admin_ids)
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(TelegramAccount.user_id))).scalars().all()
    ids.update(r for r in rows if r)
    return ids


async def capture_forwarded(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """The connected Telegram account forwards stored videos here; remember their file_ids."""
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.id not in await _allowed_uploader_ids():
        return
    origin = getattr(msg, "forward_origin", None)
    chat = getattr(origin, "chat", None)
    mid = getattr(origin, "message_id", None)
    if chat is None or mid is None:
        return
    if msg.video:
        fid, ftype = msg.video.file_id, "video"
    elif msg.photo:
        fid, ftype = msg.photo[-1].file_id, "photo"
    elif msg.document:
        fid, ftype = msg.document.file_id, "document"
    elif msg.animation:
        fid, ftype = msg.animation.file_id, "document"
    else:
        return
    async with AsyncSessionLocal() as session:
        recs = (
            await session.execute(
                select(MediaRecord).where(
                    MediaRecord.final_channel_id == chat.id, MediaRecord.final_message_id == mid
                )
            )
        ).scalars().all()
        for r in recs:
            r.bot_file_id, r.bot_file_type = fid, ftype
        await session.commit()
    logger.info("bot_file_captured", storage=chat.id, message_id=mid, matched=len(recs))


def build_app() -> Application:
    app = Application.builder().token(settings.delivery_bot_token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(
        MessageHandler(
            filters.FORWARDED & (filters.VIDEO | filters.PHOTO | filters.Document.ALL | filters.ANIMATION),
            capture_forwarded,
        )
    )
    return app


async def start_in_background() -> Optional[Application]:
    """Run polling inside the FastAPI process."""
    if not settings.delivery_bot_token:
        logger.warning("delivery_bot_disabled_no_token")
        return None
    app = build_app()
    await app.initialize()
    await app.start()
    await app.updater.start_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)
    logger.info("delivery_bot_started")
    return app


async def stop_background(app: Optional[Application]) -> None:
    if app is None:
        return
    await app.updater.stop()
    await app.stop()
    await app.shutdown()


def run_delivery_bot():
    app = build_app()
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    run_delivery_bot()
