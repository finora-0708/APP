"""Telegram Admin Control Bot – shares backend services with the website."""

from __future__ import annotations

from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.logging import get_logger
from app.database_sync import DatabaseSyncService
from app.models.system_log import SystemLog
from app.services.payment_service import PaymentService
from app.services.subscription_service import SubscriptionService
from app.api.admin import overview_stats
from sqlalchemy import select, func
from app.models import User, Payment, GeneratedLink, SourcePost

logger = get_logger(__name__)
settings = get_settings()


def _is_admin(user_id: int) -> bool:
    return user_id in settings.admin_ids


async def _log_admin(session, admin_id: int, message: str, details: str = None):
    session.add(
        SystemLog(
            level="info",
            category="admin",
            message=message,
            details=details,
            actor_id=admin_id,
            actor_type="admin",
        )
    )


class AdminBot:
    def __init__(self):
        self.payments = PaymentService()
        self.subs = SubscriptionService()
        self.sync = DatabaseSyncService()
        self._app: Optional[Application] = None

    def build_app(self) -> Application:
        if not settings.admin_bot_token:
            raise RuntimeError("ADMIN_BOT_TOKEN not configured")
        app = Application.builder().token(settings.admin_bot_token).build()
        app.add_handler(CommandHandler("start", self.cmd_start))
        app.add_handler(CommandHandler("stats", self.cmd_stats))
        app.add_handler(CommandHandler("pending", self.cmd_pending))
        app.add_handler(CommandHandler("users", self.cmd_users))
        app.add_handler(CommandHandler("plans", self.cmd_plans))
        app.add_handler(CommandHandler("links", self.cmd_links))
        app.add_handler(CommandHandler("backups", self.cmd_backups))
        app.add_handler(CommandHandler("system", self.cmd_system))
        app.add_handler(CommandHandler("automation", self.cmd_automation))
        app.add_handler(CallbackQueryHandler(self.on_callback))
        self._app = app
        return app

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not _is_admin(update.effective_user.id):
            await update.message.reply_text("Unauthorized.")
            return
        await update.message.reply_text(
            "Admin Control Bot\n\n"
            "/stats /pending /users /plans /links\n"
            "/automation /backups /system"
        )

    async def cmd_stats(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not _is_admin(update.effective_user.id):
            return
        async with AsyncSessionLocal() as session:
            # Reuse logic
            from app.api.admin import overview_stats as stats_fn
            # Direct query for bot context
            total_users = (
                await session.execute(select(func.count()).select_from(User))
            ).scalar() or 0
            pending = (
                await session.execute(
                    select(func.count())
                    .select_from(Payment)
                    .where(Payment.status == "pending")
                )
            ).scalar() or 0
            links = (
                await session.execute(select(func.count()).select_from(GeneratedLink))
            ).scalar() or 0
            completed = (
                await session.execute(
                    select(func.count())
                    .select_from(SourcePost)
                    .where(SourcePost.status == "completed")
                )
            ).scalar() or 0
            await update.message.reply_text(
                f"📊 Stats\n"
                f"Users: {total_users}\n"
                f"Pending payments: {pending}\n"
                f"Generated links: {links}\n"
                f"Completed jobs: {completed}"
            )

    async def cmd_pending(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not _is_admin(update.effective_user.id):
            return
        async with AsyncSessionLocal() as session:
            pending = await self.payments.list_pending(session)
            if not pending:
                await update.message.reply_text("No pending payments.")
                return
            for p in pending[:20]:
                user = p.user
                kb = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "✅ APPROVE", callback_data=f"pay_approve:{p.id}"
                            ),
                            InlineKeyboardButton(
                                "❌ REJECT", callback_data=f"pay_reject:{p.id}"
                            ),
                        ]
                    ]
                )
                await update.message.reply_text(
                    f"Payment #{p.id}\n"
                    f"User: {user.telegram_id if user else '?'} (@{user.username if user else ''})\n"
                    f"Amount: ₹{p.amount}\n"
                    f"UTR: {p.utr_number}\n"
                    f"Plan ID: {p.plan_id}",
                    reply_markup=kb,
                )

    async def cmd_users(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not _is_admin(update.effective_user.id):
            return
        async with AsyncSessionLocal() as session:
            total = (
                await session.execute(select(func.count()).select_from(User))
            ).scalar() or 0
            await update.message.reply_text(f"Total users: {total}")

    async def cmd_plans(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not _is_admin(update.effective_user.id):
            return
        async with AsyncSessionLocal() as session:
            plans = await self.subs.list_plans(session, active_only=False)
            lines = []
            for p in plans:
                lines.append(
                    f"{p.id}. {p.name} ₹{p.price}/{p.duration_days}d "
                    f"{'ON' if p.is_active else 'OFF'}"
                )
            await update.message.reply_text("\n".join(lines) or "No plans.")

    async def cmd_links(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not _is_admin(update.effective_user.id):
            return
        async with AsyncSessionLocal() as session:
            total = (
                await session.execute(select(func.count()).select_from(GeneratedLink))
            ).scalar() or 0
            await update.message.reply_text(f"Total generated links: {total}")

    async def cmd_backups(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not _is_admin(update.effective_user.id):
            return
        status = self.sync.get_status()
        kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🗄 Generate Backup Now", callback_data="backup_now")]]
        )
        await update.message.reply_text(
            f"GitHub sync configured: {status['github_configured']}\n"
            f"Last sync: {status['last_sync_at']}\n"
            f"Version: {status['last_sync_version']}",
            reply_markup=kb,
        )

    async def cmd_system(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not _is_admin(update.effective_user.id):
            return
        await update.message.reply_text(
            f"Env: {settings.app_env}\n"
            f"Admins: {settings.admin_ids}\n"
            f"Delivery bot configured: {bool(settings.delivery_bot_token)}\n"
            f"Admin bot configured: {bool(settings.admin_bot_token)}"
        )

    async def cmd_automation(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_user or not _is_admin(update.effective_user.id):
            return
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("▶️ Start", callback_data="auto_start"),
                    InlineKeyboardButton("⏸ Pause", callback_data="auto_pause"),
                ],
                [
                    InlineKeyboardButton("⏯ Resume", callback_data="auto_resume"),
                    InlineKeyboardButton("⏹ Stop", callback_data="auto_stop"),
                ],
            ]
        )
        await update.message.reply_text("Automation controls:", reply_markup=kb)

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        if not query or not query.from_user or not _is_admin(query.from_user.id):
            if query:
                await query.answer("Unauthorized", show_alert=True)
            return
        await query.answer()
        data = query.data or ""
        admin_id = query.from_user.id

        async with AsyncSessionLocal() as session:
            if data.startswith("pay_approve:"):
                pid = int(data.split(":")[1])
                try:
                    p = await self.payments.approve(session, pid, admin_id)
                    await _log_admin(session, admin_id, f"Approved payment {pid}")
                    await session.commit()
                    await query.edit_message_text(
                        f"✅ Payment #{pid} approved. Subscription activated."
                    )
                except Exception as e:
                    await query.edit_message_text(f"Error: {e}")

            elif data.startswith("pay_reject:"):
                pid = int(data.split(":")[1])
                try:
                    await self.payments.reject(session, pid, admin_id)
                    await _log_admin(session, admin_id, f"Rejected payment {pid}")
                    await session.commit()
                    await query.edit_message_text(f"❌ Payment #{pid} rejected.")
                except Exception as e:
                    await query.edit_message_text(f"Error: {e}")

            elif data == "backup_now":
                try:
                    sha = await self.sync.sync_now(session, reason="admin_manual")
                    await _log_admin(session, admin_id, "Manual backup", details=sha)
                    await session.commit()
                    await query.edit_message_text(f"✅ Backup committed: {sha[:12]}")
                except Exception as e:
                    await query.edit_message_text(f"Backup failed: {e}")

            elif data.startswith("auto_"):
                action = data.split("_", 1)[1]
                await _log_admin(session, admin_id, f"Automation {action}")
                await session.commit()
                await query.edit_message_text(
                    f"Automation command '{action}' recorded. "
                    "Worker will pick it up (ensure Celery worker is running)."
                )


def run_admin_bot():
    bot = AdminBot()
    app = bot.build_app()
    logger.info("admin_bot_starting")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    run_admin_bot()
