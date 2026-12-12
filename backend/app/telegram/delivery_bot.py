"""User-facing Delivery Bot.

Reply-keyboard menu (emoji coloured): Wallet, Refer & Earn, Premium, My Plan, Help.
/start <collection_id> sends the stored videos (by the bot's own file_ids).
/start ref_<code> registers a referral (+3 credits for the inviter).
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.logging import get_logger
from app.models.delivery_log import DeliveryLog
from app.models.generated_link import GeneratedLink
from app.models.media_record import MediaRecord
from app.models.payment import Payment
from app.models.referral import Referral
from app.models.subscription import Plan
from app.models.telegram_account import TelegramAccount
from app.models.user import User
from app.services.payment_service import PaymentService
from app.services.referral_service import ReferralService
from app.services.subscription_service import SubscriptionService
from app.services.user_service import UserService

logger = get_logger(__name__)
settings = get_settings()

# ---------------------------------------------------------------- menu labels
BTN_WALLET = "🟢 💰 Wallet"
BTN_REFER = "🔵 🎁 Refer & Earn"
BTN_PREMIUM = "🟡 👑 Premium Plans"
BTN_MYPLAN = "🟣 📦 My Plan"
BTN_HELP = "🔴 ❓ Help"
BTN_BACK = "⬅️ Back to Menu"
BTN_PAID = "✅ I Paid – Send UTR"
PLAN_COLORS = ["🟢", "🔵", "🟠", "🟣"]


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[BTN_WALLET, BTN_REFER], [BTN_PREMIUM, BTN_MYPLAN], [BTN_HELP]],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Menu se chuno 👇",
    )


def plans_menu(plans) -> ReplyKeyboardMarkup:
    rows = [[plan_label(p, i)] for i, p in enumerate(plans)]
    rows.append([BTN_BACK])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True)


def pay_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([[BTN_PAID], [BTN_PREMIUM, BTN_BACK]], resize_keyboard=True, is_persistent=True)


def plan_label(p: Plan, i: int = 0) -> str:
    return f"{PLAN_COLORS[i % len(PLAN_COLORS)]} 💎 ₹{int(p.price)} • {p.duration_days} days"


async def _bot_username(context: ContextTypes.DEFAULT_TYPE) -> str:
    return settings.delivery_bot_username.lstrip("@") or (await context.bot.get_me()).username


# ---------------------------------------------------------------- helpers
async def _get_user(session, tg) -> User:
    return await UserService().get_or_create(
        session, tg.id, tg.username, tg.first_name, tg.last_name, tg.language_code
    )


async def _wallet_text(session, user: User) -> str:
    sub = await SubscriptionService().get_active_subscription(session, user.id)
    refs = (
        await session.execute(
            select(func.count()).select_from(Referral).where(Referral.referrer_id == user.id)
        )
    ).scalar() or 0
    lines = [
        "💰 <b>Your Wallet</b>",
        "",
        f"🎟 Credits (free links): <b>{user.free_executions_remaining}</b>",
        f"✅ Links used: <b>{user.free_executions_used}</b>",
        f"👥 Friends invited: <b>{refs}</b>  (+{settings.referral_reward_credits} credits each)",
    ]
    if sub:
        lines.append(f"👑 Premium active till <b>{sub.expires_at:%d %b %Y}</b> (unlimited links)")
    else:
        lines.append("👑 Premium: <i>not active</i>")
    lines += ["", "Credits khatam ho jaaye to 👑 Premium lo ya 🎁 dosto ko invite karo."]
    return "\n".join(lines)


# ---------------------------------------------------------------- /start
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tg = update.effective_user
    msg = update.effective_message
    if not tg or not msg:
        return
    payload = context.args[0] if context.args else None

    # --- referral deep link: /start ref_<code>
    if payload and payload.startswith("ref_"):
        async with AsyncSessionLocal() as session:
            existed = await UserService().get_by_telegram_id(session, tg.id)
            user = await UserService().get_or_create(
                session, tg.id, tg.username, tg.first_name, tg.last_name,
                tg.language_code, referral_code=payload[4:],
            )
            referrer_tg = None
            if existed is None and user.referred_by_id:
                ref_user = await session.get(User, user.referred_by_id)
                referrer_tg = ref_user.telegram_id if ref_user else None
            credits = user.free_executions_remaining
            await session.commit()
        if referrer_tg:
            try:
                await context.bot.send_message(
                    referrer_tg,
                    f"🎉 Tumhare invite se ek naya dost juda!\n"
                    f"💰 Wallet mein +{settings.referral_reward_credits} credits add ho gaye.",
                )
            except Exception:  # noqa: BLE001
                pass
        await msg.reply_text(
            f"👋 Welcome! Tumhare wallet mein 🎟 {credits} free links hain.\n"
            "Channel ka link kholo aur video pao. Menu neeche hai 👇",
            reply_markup=main_menu(),
        )
        return

    if not payload:
        async with AsyncSessionLocal() as session:
            user = await _get_user(session, tg)
            credits = user.free_executions_remaining
            await session.commit()
        await msg.reply_text(
            f"👋 Welcome <b>{html.escape(tg.first_name or '')}</b>!\n\n"
            f"🎟 Tumhare paas <b>{credits}</b> free links hain.\n"
            "Channel se link kholo, video yahin mil jaayegi.\n\n"
            "Neeche menu se wallet, referral aur premium dekho 👇",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu(),
        )
        return

    await deliver_collection(update, context, payload)


async def deliver_collection(update: Update, context: ContextTypes.DEFAULT_TYPE, payload: str):
    tg = update.effective_user
    msg = update.effective_message

    async with AsyncSessionLocal() as session:
        user = await _get_user(session, tg)
        res = await session.execute(
            select(GeneratedLink).where(
                GeneratedLink.collection_id == payload, GeneratedLink.status == "active"
            )
        )
        link = res.scalar_one_or_none()
        if link is None or not link.storage_channel_id:
            await msg.reply_text("❌ Ye link invalid ya expire ho gaya hai.", reply_markup=main_menu())
            await session.commit()
            return

        subs = SubscriptionService()
        access = await subs.user_can_execute(session, user)
        log = DeliveryLog(user_id=user.id, generated_link_id=link.id, collection_id=payload)
        session.add(log)
        if not access["allowed"]:
            log.status = "no_access"
            await session.commit()
            await msg.reply_text(
                "😕 <b>Free links khatam!</b>\n\n"
                f"🎁 Ek dost invite karo = +{settings.referral_reward_credits} credits\n"
                "👑 Ya Premium lo – unlimited links.\n\nMenu se chuno 👇",
                parse_mode=ParseMode.HTML,
                reply_markup=main_menu(),
            )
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
        credits_left = user.free_executions_remaining
        used_free = bool(access.get("free"))
        await session.commit()

        if sent:
            note = f"✅ {sent} file(s) bhej di."
            if used_free:
                note += f"  🎟 Credits left: <b>{credits_left}</b>"
            await msg.reply_text(note, parse_mode=ParseMode.HTML, reply_markup=main_menu())
        else:
            await msg.reply_text("⚠️ Files abhi nahi bhej paaye. Thodi der baad try karo.", reply_markup=main_menu())
            for admin_id in settings.admin_ids:
                try:
                    await context.bot.send_message(
                        admin_id,
                        f"Delivery failed for link {payload} (storage {link.storage_channel_id}).\n"
                        f"Reason: {last_error}\n"
                        "Old link without bot file? Run the batch again for this post.",
                    )
                except Exception:  # noqa: BLE001
                    pass


# ---------------------------------------------------------------- menu screens
async def show_wallet(update, context):
    async with AsyncSessionLocal() as session:
        user = await _get_user(session, update.effective_user)
        text = await _wallet_text(session, user)
        await session.commit()
    context.user_data.pop("state", None)
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=main_menu())


async def show_refer(update, context):
    async with AsyncSessionLocal() as session:
        user = await _get_user(session, update.effective_user)
        stats = await ReferralService().stats(session, user.id)
        code = user.referral_code
        await session.commit()
    uname = await _bot_username(context)
    link = f"https://t.me/{uname}?start=ref_{code}"
    context.user_data.pop("state", None)
    await update.effective_message.reply_text(
        "🎁 <b>Refer & Earn</b>\n\n"
        f"Har dost ke join karne par tumhe <b>+{settings.referral_reward_credits} credits</b> milenge 💰\n\n"
        f"🔗 Tumhara link:\n<code>{link}</code>\n\n"
        f"👥 Invited: <b>{stats['total_invitations']}</b>\n"
        f"🎉 Rewarded: <b>{stats['successful_rewards']}</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu(),
    )


async def show_myplan(update, context):
    async with AsyncSessionLocal() as session:
        user = await _get_user(session, update.effective_user)
        sub = await SubscriptionService().get_active_subscription(session, user.id)
        pend = (
            await session.execute(
                select(func.count()).select_from(Payment).where(
                    Payment.user_id == user.id, Payment.status == "pending"
                )
            )
        ).scalar() or 0
        plan_name = None
        if sub:
            plan = await session.get(Plan, sub.plan_id)
            plan_name = plan.name if plan else "Premium"
        await session.commit()
    context.user_data.pop("state", None)
    if sub:
        text = (
            f"👑 <b>{html.escape(plan_name)}</b> active\n"
            f"📅 Valid till: <b>{sub.expires_at:%d %b %Y}</b>\n♾ Unlimited links"
        )
    else:
        text = "📦 Koi premium plan active nahi.\n🎟 Free credits wallet mein dekho."
    if pend:
        text += f"\n\n⏳ {pend} payment approval ka wait kar rahi hai."
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=main_menu())


async def show_help(update, context):
    context.user_data.pop("state", None)
    await update.effective_message.reply_text(
        "❓ <b>Help</b>\n\n"
        "1️⃣ Channel ka link kholo – video yahin aa jaati hai.\n"
        f"2️⃣ Pehle {settings.default_free_executions} links free hain 🎟\n"
        f"3️⃣ Dost invite karo = +{settings.referral_reward_credits} credits 🎁\n"
        "4️⃣ Unlimited ke liye 👑 Premium lo (UPI se payment).\n\n"
        "Payment ke baad UTR bhejo, admin approve karte hi plan chalu ✅",
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu(),
    )


async def show_plans(update, context):
    async with AsyncSessionLocal() as session:
        plans = await SubscriptionService().list_plans(session)
    context.user_data["state"] = "choose_plan"
    context.user_data["plans"] = {plan_label(p, i): p.id for i, p in enumerate(plans)}
    lines = ["👑 <b>Premium Plans</b>", "", "♾ Unlimited links poore period tak", ""]
    for i, p in enumerate(plans):
        lines.append(f"{PLAN_COLORS[i % len(PLAN_COLORS)]} <b>₹{int(p.price)}</b> – {p.duration_days} days")
    lines += ["", "Plan chuno 👇"]
    await update.effective_message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=plans_menu(plans)
    )


async def choose_plan(update, context, plan_id: int):
    async with AsyncSessionLocal() as session:
        plan = await session.get(Plan, plan_id)
    if not plan or not plan.is_active:
        await show_plans(update, context)
        return
    context.user_data["state"] = "await_paid"
    context.user_data["plan_id"] = plan.id
    if not settings.upi_id:
        await update.effective_message.reply_text(
            "⚠️ Payment abhi setup nahi hai. Admin se contact karo.", reply_markup=main_menu()
        )
        return
    payee = html.escape(settings.upi_payee_name or "")
    await update.effective_message.reply_text(
        f"💳 <b>Payment – ₹{int(plan.price)} / {plan.duration_days} days</b>\n\n"
        f"1️⃣ UPI se ₹{int(plan.price)} bhejo:\n"
        f"🏦 UPI ID: <code>{html.escape(settings.upi_id)}</code>\n"
        + (f"👤 Name: {payee}\n" if payee else "")
        + "\n2️⃣ Payment ke baad <b>✅ I Paid</b> dabao aur UTR / Transaction ID bhejo.",
        parse_mode=ParseMode.HTML,
        reply_markup=pay_menu(),
    )


async def submit_utr(update, context, utr: str):
    tg = update.effective_user
    plan_id = context.user_data.get("plan_id")
    if not plan_id:
        await show_plans(update, context)
        return
    async with AsyncSessionLocal() as session:
        user = await _get_user(session, tg)
        dup = (
            await session.execute(select(Payment).where(Payment.utr_number == utr))
        ).scalar_one_or_none()
        if dup:
            await session.commit()
            await update.effective_message.reply_text(
                "⚠️ Ye UTR pehle use ho chuka hai. Sahi UTR bhejo.", reply_markup=pay_menu()
            )
            return
        try:
            pay = await PaymentService().create_payment_request(session, user, plan_id, utr)
        except ValueError as e:
            await session.commit()
            await update.effective_message.reply_text(f"❌ {e}", reply_markup=main_menu())
            return
        plan = await session.get(Plan, plan_id)
        pid, amount = pay.id, int(pay.amount)
        name = html.escape(tg.first_name or "")
        await session.commit()
    context.user_data.pop("state", None)
    context.user_data.pop("plan_id", None)
    await update.effective_message.reply_text(
        "⏳ <b>Payment request mil gayi!</b>\nAdmin approve karte hi tumhara plan chalu ho jaayega ✅",
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu(),
    )
    kb = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("✅ Approve", callback_data=f"pay:ok:{pid}"),
            InlineKeyboardButton("❌ Reject", callback_data=f"pay:no:{pid}"),
        ]]
    )
    for admin_id in settings.admin_ids:
        try:
            await context.bot.send_message(
                admin_id,
                f"💳 <b>New payment #{pid}</b>\nUser: {name} (<code>{tg.id}</code>)\n"
                f"Plan: {html.escape(plan.name)} – ₹{amount}\nUTR: <code>{html.escape(utr)}</code>",
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
        except Exception:  # noqa: BLE001
            logger.error("admin_notify_failed", admin=admin_id)


async def on_pay_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q or q.from_user.id not in settings.admin_ids:
        if q:
            await q.answer("Admin only", show_alert=True)
        return
    _, action, pid = q.data.split(":")
    pid = int(pid)
    async with AsyncSessionLocal() as session:
        svc = PaymentService()
        try:
            if action == "ok":
                pay = await svc.approve(session, pid, q.from_user.id)
            else:
                pay = await svc.reject(session, pid, q.from_user.id)
            user = await session.get(User, pay.user_id)
            user_tg = user.telegram_id if user else None
            await session.commit()
        except ValueError as e:
            await q.answer(str(e), show_alert=True)
            return
    await q.answer("Done")
    await q.edit_message_text(f"{q.message.text}\n\n{'✅ APPROVED' if action == 'ok' else '❌ REJECTED'}")
    if user_tg:
        try:
            await context.bot.send_message(
                user_tg,
                "🎉 Payment approve ho gayi! 👑 Premium chalu – unlimited links." if action == "ok"
                else "❌ Payment reject ho gayi. Sahi UTR ke saath dobara try karo ya admin se baat karo.",
                reply_markup=main_menu(),
            )
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- text router
async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.text or not update.effective_user:
        return
    t = msg.text.strip()
    state = context.user_data.get("state")

    if t == BTN_WALLET:
        return await show_wallet(update, context)
    if t == BTN_REFER:
        return await show_refer(update, context)
    if t == BTN_MYPLAN:
        return await show_myplan(update, context)
    if t == BTN_HELP:
        return await show_help(update, context)
    if t == BTN_PREMIUM:
        return await show_plans(update, context)
    if t == BTN_BACK:
        context.user_data.pop("state", None)
        await msg.reply_text("🏠 Main menu", reply_markup=main_menu())
        return
    plans = context.user_data.get("plans") or {}
    if t in plans:
        return await choose_plan(update, context, plans[t])
    if t == BTN_PAID and context.user_data.get("plan_id"):
        context.user_data["state"] = "await_utr"
        await msg.reply_text(
            "✍️ Apna <b>UTR / Transaction ID</b> bhejo (12 digit number):",
            parse_mode=ParseMode.HTML,
            reply_markup=pay_menu(),
        )
        return
    if state == "await_utr":
        if re.fullmatch(r"[A-Za-z0-9]{8,30}", t):
            return await submit_utr(update, context, t)
        await msg.reply_text("⚠️ UTR sahi nahi lag raha (8-30 letters/digits). Dobara bhejo.", reply_markup=pay_menu())
        return
    await msg.reply_text("Menu se option chuno 👇", reply_markup=main_menu())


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
    for cmd, fn in (("menu", show_help), ("wallet", show_wallet), ("refer", show_refer), ("premium", show_plans)):
        app.add_handler(CommandHandler(cmd, fn))
    app.add_handler(CallbackQueryHandler(on_pay_callback, pattern=r"^pay:(ok|no):\d+$"))
    app.add_handler(
        MessageHandler(
            filters.FORWARDED & (filters.VIDEO | filters.PHOTO | filters.Document.ALL | filters.ANIMATION),
            capture_forwarded,
        )
    )
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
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
