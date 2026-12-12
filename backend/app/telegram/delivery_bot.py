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
from telegram.ext import Application, CommandHandler, ContextTypes

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.logging import get_logger
from app.models.delivery_log import DeliveryLog
from app.models.generated_link import GeneratedLink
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

        ids = json.loads(link.final_channel_message_ids or "[]")
        sent = failed = 0
        last_error = ""
        for i in range(0, len(ids), 50):
            chunk = ids[i : i + 50]
            try:
                await context.bot.copy_messages(
                    chat_id=msg.chat_id,
                    from_chat_id=link.storage_channel_id,
                    message_ids=chunk,
                )
                sent += len(chunk)
                continue
            except Exception as exc:  # noqa: BLE001
                last_error = f"{type(exc).__name__}: {exc}"
                logger.error("delivery_copy_batch_failed", error=last_error,
                             storage=link.storage_channel_id, ids=chunk)
            # fallback: one by one (a single deleted message must not block the rest)
            for mid in chunk:
                try:
                    await context.bot.copy_message(
                        chat_id=msg.chat_id, from_chat_id=link.storage_channel_id, message_id=mid
                    )
                    sent += 1
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    last_error = f"{type(exc).__name__}: {exc}"
                    logger.error("delivery_copy_failed", error=last_error,
                                 storage=link.storage_channel_id, message_id=mid)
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
                        "Check: bot must be ADMIN of the Storage channel and the stored messages must exist.",
                    )
                except Exception:  # noqa: BLE001
                    pass


def build_app() -> Application:
    app = Application.builder().token(settings.delivery_bot_token).build()
    app.add_handler(CommandHandler("start", cmd_start))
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
