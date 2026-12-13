"""User-facing Delivery Bot.

Reply-keyboard menu: Wallet, Refer & Earn, Premium, My Plan, Help.
/start <collection_id> delivers the stored files; they are auto-deleted after
settings.delivery_ttl_minutes. /start ref_<code> registers a referral.
All user-facing text is rendered in Unicode small caps via sc().
"""

from __future__ import annotations

import asyncio
import html
import io
import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import quote

from sqlalchemy import delete, func, select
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
from app.models.sent_message import SentMessage
from app.models.subscription import Plan
from app.models.telegram_account import TelegramAccount
from app.models.user import User
from app.services.payment_service import PaymentService
from app.services.referral_service import ReferralService
from app.services.subscription_service import SubscriptionService
from app.services.user_service import UserService

logger = get_logger(__name__)
settings = get_settings()

# ------------------------------------------------------------------ small caps
_SC = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
)
# segments that must stay untouched: raw(...) values, <code>, html tags, urls, entities
_SKIP = re.compile(r"(\x00.*?\x00|<code>.*?</code>|<[^>]+>|https?://\S+|&\w+;)", re.S)


def raw(value) -> str:
    """Mark dynamic text (names, ids) so sc() leaves it as is."""
    return f"\x00{value}\x00"


def sc(text: str) -> str:
    out = []
    for part in _SKIP.split(text):
        if part.startswith("\x00"):
            out.append(part.strip("\x00"))
        elif part.startswith("<") or part.startswith("http") or part.startswith("&"):
            out.append(part)
        else:
            out.append(part.lower().translate(_SC))
    return "".join(out)


async def _reply(msg, text: str, **kw):
    kw.setdefault("parse_mode", ParseMode.HTML)
    return await msg.reply_text(sc(text), **kw)


async def _send(bot, chat_id, text: str, **kw):
    kw.setdefault("parse_mode", ParseMode.HTML)
    return await bot.send_message(chat_id, sc(text), **kw)


# ------------------------------------------------------------------ menu
BTN_WALLET = sc("🟢 💰 Wallet")
BTN_REFER = sc("🔵 🎁 Refer & Earn")
BTN_PREMIUM = sc("🟡 👑 Premium Plans")
BTN_MYPLAN = sc("🟣 📦 My Plan")
BTN_HELP = sc("🔴 ❓ Help")
BTN_BACK = sc("⬅️ Back to Menu")
BTN_PAID = sc("✅ I Have Paid")
PLAN_COLORS = ["🟢", "🔵", "🟠", "🟣"]


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[BTN_WALLET, BTN_REFER], [BTN_PREMIUM, BTN_MYPLAN], [BTN_HELP]],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder=sc("Choose an option"),
    )


def plans_menu(plans) -> ReplyKeyboardMarkup:
    rows = [[plan_label(p, i)] for i, p in enumerate(plans)]
    rows.append([BTN_BACK])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True)


def pay_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([[BTN_PAID], [BTN_PREMIUM, BTN_BACK]], resize_keyboard=True, is_persistent=True)


def plan_label(p: Plan, i: int = 0) -> str:
    return sc(f"{PLAN_COLORS[i % len(PLAN_COLORS)]} 💎 ₹{int(p.price)} • {p.duration_days} days")


async def _bot_username(context) -> str:
    return settings.delivery_bot_username.lstrip("@") or (await context.bot.get_me()).username


# ------------------------------------------------------------------ force join
async def _join_channels():
    from app.models.force_join import ForceJoinChannel

    async with AsyncSessionLocal() as s:
        return (
            await s.execute(select(ForceJoinChannel).where(ForceJoinChannel.is_active == True))  # noqa: E712
        ).scalars().all()


async def _missing_channels(context, user_id: int):
    """Channels the user still has to join. Channels the bot cannot check fail open."""
    if user_id in settings.admin_ids:
        return []
    missing = []
    for ch in await _join_channels():
        if not ch.chat_ref:
            continue  # private invite link without id: cannot verify
        ref = int(ch.chat_ref) if re.fullmatch(r"-?\d+", ch.chat_ref) else ch.chat_ref
        try:
            m = await context.bot.get_chat_member(ref, user_id)
            if m.status not in ("member", "administrator", "creator", "restricted"):
                missing.append(ch)
        except Exception as exc:  # noqa: BLE001
            logger.error("force_join_check_failed", channel=ch.chat_ref, error=str(exc)[:150])
    return missing


async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Returns True when the user may continue; otherwise asks them to join every required channel."""
    tg = update.effective_user
    missing = await _missing_channels(context, tg.id)
    if not missing:
        return True
    context.user_data["pending_args"] = list(context.args or [])
    rows = [
        [InlineKeyboardButton(sc(f"📢 Join {c.title or 'Channel ' + str(i + 1)}"), url=c.link)]
        for i, c in enumerate(missing)
    ]
    rows.append([InlineKeyboardButton(sc("✅ I Have Joined"), callback_data="joined:check")])
    await _reply(
        update.effective_message,
        "🔒 <b>Access Restricted</b>\n\nTo use this bot, please join the channel(s) below, "
        "then tap <b>I Have Joined</b>.",
        reply_markup=InlineKeyboardMarkup(rows),
    )
    return False


async def on_joined_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if await _missing_channels(context, q.from_user.id):
        await q.answer(sc("Please join all channels first."), show_alert=True)
        return
    await q.answer(sc("Verified"))
    try:
        await q.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    context.args = context.user_data.pop("pending_args", [])
    await cmd_start(update, context)


def gated(fn):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *a, **k):
        if update.effective_user and not await gate(update, context):
            return
        return await fn(update, context, *a, **k)

    return wrapper


# ------------------------------------------------------------------ helpers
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
        f"🎟 Available credits: <b>{user.free_executions_remaining}</b>",
        f"✅ Links opened: <b>{user.free_executions_used}</b>",
        f"👥 Friends invited: <b>{refs}</b> (+{settings.referral_reward_credits} credits each)",
    ]
    if sub:
        lines.append(f"👑 Premium active until <b>{sub.expires_at:%d %b %Y}</b> (unlimited links)")
    else:
        lines.append("👑 Premium: <i>not active</i>")
    lines += ["", "When your credits run out, upgrade to Premium or invite friends to earn more."]
    return "\n".join(lines)


async def _record_sent(chat_id: int, message_ids: list[int]) -> None:
    if not message_ids:
        return
    when = datetime.now(timezone.utc) + timedelta(minutes=settings.delivery_ttl_minutes)
    async with AsyncSessionLocal() as s:
        s.add_all([SentMessage(chat_id=chat_id, message_id=m, delete_at=when) for m in message_ids])
        await s.commit()


async def sweep_expired(bot) -> int:
    """Delete delivered files whose time is up. Survives restarts (state is in the DB)."""
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(select(SentMessage).where(SentMessage.delete_at <= now).limit(200))
        ).scalars().all()
        for r in rows:
            try:
                await bot.delete_message(r.chat_id, r.message_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("sweep_delete_failed", chat=r.chat_id, msg=r.message_id, error=str(exc)[:120])
            await s.delete(r)
        await s.commit()
    return len(rows)


async def _sweeper_loop(bot) -> None:
    while True:
        try:
            await sweep_expired(bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error("sweeper_error", error=str(exc))
        await asyncio.sleep(30)


# ------------------------------------------------------------------ /start
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tg = update.effective_user
    msg = update.effective_message
    if not tg or not msg:
        return
    if not await gate(update, context):
        return
    payload = context.args[0] if context.args else None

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
                await _send(
                    context.bot, referrer_tg,
                    "🎉 <b>New referral!</b>\nA friend joined using your link.\n"
                    f"💰 +{settings.referral_reward_credits} credits were added to your wallet.",
                )
            except Exception:  # noqa: BLE001
                pass
        await _reply(
            msg,
            f"👋 <b>Welcome!</b>\nYou have 🎟 <b>{credits}</b> free credits.\n"
            "Open a channel link to receive your files. Use the menu below.",
            reply_markup=main_menu(),
        )
        return

    if not payload:
        async with AsyncSessionLocal() as session:
            user = await _get_user(session, tg)
            credits = user.free_executions_remaining
            await session.commit()
        await _reply(
            msg,
            f"👋 <b>Welcome, {raw(html.escape(tg.first_name or 'there'))}!</b>\n\n"
            f"🎟 Available credits: <b>{credits}</b>\n"
            "Open a link from our channel and your files will be delivered here.\n\n"
            "Use the menu below to manage your wallet, referrals and premium plan.",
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
            await _reply(msg, "❌ This link is invalid or has expired.", reply_markup=main_menu())
            await session.commit()
            return

        subs = SubscriptionService()
        access = await subs.user_can_execute(session, user)
        log = DeliveryLog(user_id=user.id, generated_link_id=link.id, collection_id=payload)
        session.add(log)
        if not access["allowed"]:
            log.status = "no_access"
            await session.commit()
            await _reply(
                msg,
                "😕 <b>You are out of credits.</b>\n\n"
                f"🎁 Invite a friend and earn +{settings.referral_reward_credits} credits.\n"
                "👑 Or upgrade to Premium for unlimited links.\n\nChoose an option below.",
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
        protect = settings.protect_content
        sent = failed = 0
        sent_ids: list[int] = []
        last_error = ""
        for rec in records:
            try:
                if rec.bot_file_id:
                    if rec.bot_file_type == "video":
                        m = await context.bot.send_video(msg.chat_id, rec.bot_file_id, supports_streaming=True, protect_content=protect)
                    elif rec.bot_file_type == "photo":
                        m = await context.bot.send_photo(msg.chat_id, rec.bot_file_id, protect_content=protect)
                    else:
                        m = await context.bot.send_document(msg.chat_id, rec.bot_file_id, protect_content=protect)
                else:
                    m = await context.bot.copy_message(
                        chat_id=msg.chat_id,
                        from_chat_id=link.storage_channel_id,
                        message_id=rec.final_message_id,
                        protect_content=protect,
                    )
                sent += 1
                sent_ids.append(m.message_id)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                last_error = f"{type(exc).__name__}: {exc}"
                logger.error("delivery_send_failed", error=last_error, record=rec.id)

        if last_error:
            log.error_message = last_error[:500]
        log.files_sent, log.files_failed = sent, failed
        log.status = "completed" if sent and not failed else ("failed" if not sent else "in_progress")
        log.completed_at = datetime.now(timezone.utc)
        used_free = bool(access.get("free"))
        if sent:
            log.used_free_execution = used_free
            log.used_subscription = not used_free
            await subs.consume_execution(session, user, used_free, access.get("subscription"))
        credits_left = user.free_executions_remaining
        await session.commit()

    if sent:
        await _record_sent(msg.chat_id, sent_ids)
        note = (
            f"✅ <b>{sent} file{'s' if sent != 1 else ''} sent successfully!</b>\n\n"
            "❗️ <b>IMPORTANT</b> ❗️\n\n"
            f"These files will be deleted in <b>{settings.delivery_ttl_minutes} minutes</b> 🫥 "
            "(due to copyright issues).\n\n"
            + (
                "They are protected: forwarding, copying and saving are disabled."
                if protect
                else "Please forward them to your <b>Saved Messages</b> and download them there."
            )
        )
        if used_free:
            note += f"\n\n🎟 Credits remaining: <b>{credits_left}</b>"
        await _reply(msg, note, reply_markup=main_menu())
    else:
        await _reply(
            msg, "⚠️ We could not deliver your files right now. Please try again shortly.",
            reply_markup=main_menu(),
        )
        for admin_id in settings.admin_ids:
            try:
                await context.bot.send_message(
                    admin_id,
                    f"Delivery failed for link {payload} (storage {link.storage_channel_id}).\n"
                    f"Reason: {last_error}",
                )
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------ menu screens
@gated
async def show_wallet(update, context):
    async with AsyncSessionLocal() as session:
        user = await _get_user(session, update.effective_user)
        text = await _wallet_text(session, user)
        await session.commit()
    context.user_data.pop("state", None)
    await _reply(update.effective_message, text, reply_markup=main_menu())


@gated
async def show_refer(update, context):
    async with AsyncSessionLocal() as session:
        user = await _get_user(session, update.effective_user)
        stats = await ReferralService().stats(session, user.id)
        code = user.referral_code
        await session.commit()
    uname = await _bot_username(context)
    link = f"https://t.me/{uname}?start=ref_{code}"
    context.user_data.pop("state", None)
    await _reply(
        update.effective_message,
        "🎁 <b>Refer & Earn</b>\n\n"
        f"Earn <b>+{settings.referral_reward_credits} credits</b> for every friend who joins through your link.\n\n"
        f"🔗 Your referral link:\n<code>{link}</code>\n\n"
        f"👥 Invited: <b>{stats['total_invitations']}</b>\n"
        f"🎉 Rewarded: <b>{stats['successful_rewards']}</b>",
        reply_markup=main_menu(),
    )


@gated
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
            f"👑 <b>{raw(html.escape(plan_name))}</b> is active\n"
            f"📅 Valid until: <b>{sub.expires_at:%d %b %Y}</b>\n♾ Unlimited links"
        )
    else:
        text = "📦 You do not have an active premium plan.\n🎟 Check your wallet for remaining credits."
    if pend:
        text += f"\n\n⏳ {pend} payment(s) awaiting approval."
    await _reply(update.effective_message, text, reply_markup=main_menu())


@gated
async def show_help(update, context):
    context.user_data.pop("state", None)
    await _reply(
        update.effective_message,
        "❓ <b>Help</b>\n\n"
        "1️⃣ Open a link from our channel to receive your files here.\n"
        f"2️⃣ Every new user starts with {settings.default_free_executions} free credits 🎟\n"
        f"3️⃣ Invite friends and earn +{settings.referral_reward_credits} credits each 🎁\n"
        "4️⃣ Upgrade to 👑 Premium for unlimited links, paid via UPI.\n\n"
        "After paying, send your UTR number. Your plan activates as soon as an admin approves it ✅\n\n"
        "Having a problem? Tap <b>Contact Support</b> below and message us.",
        reply_markup=main_menu(),
    )
    sup = settings.support_bot_username.lstrip("@")
    await _reply(
        update.effective_message,
        "💬 <b>Need help?</b> We reply as soon as possible.",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton(sc("💬 Contact Support"), url=f"https://t.me/{sup}")]]
        ),
    )


@gated
async def show_plans(update, context):
    async with AsyncSessionLocal() as session:
        plans = await SubscriptionService().list_plans(session)
    context.user_data["state"] = "choose_plan"
    context.user_data["plans"] = {plan_label(p, i): p.id for i, p in enumerate(plans)}
    lines = ["👑 <b>Premium Plans</b>", "", "♾ Unlimited links for the full plan period", ""]
    for i, p in enumerate(plans):
        lines.append(f"{PLAN_COLORS[i % len(PLAN_COLORS)]} <b>₹{int(p.price)}</b> for {p.duration_days} days")
    lines += ["", "Select a plan below."]
    await _reply(update.effective_message, "\n".join(lines), reply_markup=plans_menu(plans))


def _upi_qr(amount: int, plan_name: str) -> Optional[io.BytesIO]:
    try:
        import qrcode

        uri = (
            f"upi://pay?pa={quote(settings.upi_id)}&pn={quote(settings.upi_payee_name or 'Payee')}"
            f"&am={amount}.00&cu=INR&tn={quote('Premium ' + plan_name)}"
        )
        img = qrcode.make(uri, box_size=10, border=3)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return buf
    except Exception as exc:  # noqa: BLE001
        logger.error("qr_failed", error=str(exc))
        return None


async def choose_plan(update, context, plan_id: int):
    async with AsyncSessionLocal() as session:
        plan = await session.get(Plan, plan_id)
    if not plan or not plan.is_active:
        await show_plans(update, context)
        return
    context.user_data["state"] = "await_paid"
    context.user_data["plan_id"] = plan.id
    msg = update.effective_message
    if not settings.upi_id:
        await _reply(msg, "⚠️ Payments are not configured yet. Please contact the admin.", reply_markup=main_menu())
        return
    amount = int(plan.price)
    payee = settings.upi_payee_name
    caption = (
        f"💳 <b>Payment: ₹{amount} for {plan.duration_days} days</b>\n\n"
        f"1️⃣ Scan the QR code with any UPI app. The amount ₹{amount} is pre-filled.\n"
        f"🏦 UPI ID: <code>{html.escape(settings.upi_id)}</code>\n"
        + (f"👤 Name: {raw(html.escape(payee))}\n" if payee else "")
        + "\n2️⃣ After paying, tap <b>I Have Paid</b> and send your UTR / transaction ID."
    )
    qr = _upi_qr(amount, plan.name)
    if qr:
        await msg.reply_photo(qr, caption=sc(caption), parse_mode=ParseMode.HTML, reply_markup=pay_menu())
    else:
        await _reply(msg, caption, reply_markup=pay_menu())


async def submit_utr(update, context, utr: str):
    tg = update.effective_user
    msg = update.effective_message
    plan_id = context.user_data.get("plan_id")
    if not plan_id:
        await show_plans(update, context)
        return
    async with AsyncSessionLocal() as session:
        user = await _get_user(session, tg)
        dup = (await session.execute(select(Payment).where(Payment.utr_number == utr))).scalar_one_or_none()
        if dup:
            await session.commit()
            await _reply(msg, "⚠️ This UTR has already been used. Please send a valid one.", reply_markup=pay_menu())
            return
        try:
            pay = await PaymentService().create_payment_request(session, user, plan_id, utr)
        except ValueError as e:
            await session.commit()
            await _reply(msg, f"❌ {raw(html.escape(str(e)))}", reply_markup=main_menu())
            return
        plan = await session.get(Plan, plan_id)
        pid, amount = pay.id, int(pay.amount)
        name = html.escape(tg.first_name or "")
        await session.commit()
    context.user_data.pop("state", None)
    context.user_data.pop("plan_id", None)
    await _reply(
        msg,
        "⏳ <b>Payment request received.</b>\nYour plan will be activated as soon as an admin approves it ✅",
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
                f"Plan: {html.escape(plan.name)} - ₹{amount}\nUTR: <code>{html.escape(utr)}</code>",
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
            await _send(
                context.bot, user_tg,
                "🎉 <b>Payment approved.</b> Your Premium plan is now active with unlimited links." if action == "ok"
                else "❌ <b>Payment rejected.</b> Please retry with a valid UTR or contact the admin.",
                reply_markup=main_menu(),
            )
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ text router
async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.text or not update.effective_user:
        return
    if not await gate(update, context):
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
        await _reply(msg, "🏠 Main menu", reply_markup=main_menu())
        return
    plans = context.user_data.get("plans") or {}
    if t in plans:
        return await choose_plan(update, context, plans[t])
    if t == BTN_PAID and context.user_data.get("plan_id"):
        context.user_data["state"] = "await_utr"
        await _reply(msg, "✍️ Please send your <b>UTR / transaction ID</b>:", reply_markup=pay_menu())
        return
    if state == "await_utr":
        if re.fullmatch(r"[A-Za-z0-9]{8,30}", t):
            return await submit_utr(update, context, t)
        await _reply(msg, "⚠️ That UTR looks invalid (8-30 letters or digits). Please try again.", reply_markup=pay_menu())
        return
    await _reply(msg, "Please choose an option from the menu below.", reply_markup=main_menu())


# ------------------------------------------------------------------ account forwards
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


_sweeper: Optional[asyncio.Task] = None


def build_app() -> Application:
    app = Application.builder().token(settings.delivery_bot_token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    for cmd, fn in (("menu", show_help), ("wallet", show_wallet), ("refer", show_refer), ("premium", show_plans)):
        app.add_handler(CommandHandler(cmd, fn))
    app.add_handler(CallbackQueryHandler(on_pay_callback, pattern=r"^pay:(ok|no):\d+$"))
    app.add_handler(CallbackQueryHandler(on_joined_callback, pattern=r"^joined:check$"))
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
    global _sweeper
    _sweeper = asyncio.create_task(_sweeper_loop(app.bot))
    logger.info("delivery_bot_started")
    return app


async def stop_background(app: Optional[Application]) -> None:
    if app is None:
        return
    if _sweeper:
        _sweeper.cancel()
    await app.updater.stop()
    await app.stop()
    await app.shutdown()


def run_delivery_bot():
    app = build_app()
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    run_delivery_bot()
