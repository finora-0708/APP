"""Settings and bot messages the admin can change from the website (stored in the DB).

Falls back to environment settings / built-in defaults, so nothing breaks when nothing is saved.
"""

from __future__ import annotations

from typing import Any, Dict

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.models.automation import AutomationSettings

# name -> (type, description)
CONFIG_FIELDS: Dict[str, tuple] = {
    "upi_id": (str, "UPI ID that receives payments"),
    "upi_payee_name": (str, "Name shown in the UPI app"),
    "support_bot_username": (str, "Support bot (Powered By link and Contact Support button), without @"),
    "referral_reward_credits": (int, "Credits the inviter gets for each new friend"),
    "delivery_ttl_minutes": (int, "Minutes after which delivered files are deleted"),
    "protect_content": (bool, "Block forwarding, copying and saving of delivered files"),
}

# key -> (title, template, variables)
MESSAGES: Dict[str, tuple] = {
    "welcome": (
        "Welcome (/start)",
        "👋 <b>Welcome, {name}!</b>\n\n🎟 Available credits: <b>{credits}</b>\n"
        "Open a link from our channel and your files will be delivered here.\n\n"
        "Use the menu below to manage your wallet, referrals and premium plan.",
        "{name} {credits}",
    ),
    "referral_welcome": (
        "Welcome via referral link",
        "👋 <b>Welcome!</b>\nYou have 🎟 <b>{credits}</b> free credits.\n"
        "Open a channel link to receive your files. Use the menu below.",
        "{credits}",
    ),
    "referral_reward": (
        "Message to the inviter",
        "🎉 <b>New referral!</b>\nA friend joined using your link.\n"
        "💰 +{reward} credits were added to your wallet.",
        "{reward}",
    ),
    "access_restricted": (
        "Force join (join channels first)",
        "🔒 <b>Access Restricted</b>\n\nTo use this bot, please join the channel(s) below, "
        "then tap <b>I Have Joined</b>.",
        "",
    ),
    "invalid_link": ("Invalid or expired link", "❌ This link is invalid or has expired.", ""),
    "out_of_credits": (
        "Out of credits",
        "😕 <b>You are out of credits.</b>\n\n🎁 Invite a friend and earn +{reward} credits.\n"
        "👑 Or upgrade to Premium for unlimited links.\n\nChoose an option below.",
        "{reward}",
    ),
    "delivery_success": (
        "After files are delivered",
        "✅ <b>{files} sent successfully!</b>\n\n❗️ <b>IMPORTANT</b> ❗️\n\n"
        "These files will be deleted in <b>{minutes} minutes</b> 🫥 (due to copyright issues).\n\n{note}",
        "{files} {minutes} {note}",
    ),
    "delivery_failed": (
        "Delivery failed",
        "⚠️ We could not deliver your files right now. Please try again shortly.",
        "",
    ),
    "help": (
        "Help screen",
        "❓ <b>Help</b>\n\n1️⃣ Open a link from our channel to receive your files here.\n"
        "2️⃣ Every new user starts with {free} free credits 🎟\n"
        "3️⃣ Invite friends and earn +{reward} credits each 🎁\n"
        "4️⃣ Upgrade to 👑 Premium for unlimited links, paid via UPI.\n\n"
        "After paying, send your UTR number. Your plan activates as soon as an admin approves it ✅\n\n"
        "Having a problem? Tap <b>Contact Support</b> below and message us.",
        "{free} {reward}",
    ),
    "plans_header": (
        "Premium plans header",
        "👑 <b>Premium Plans</b>\n\n♾ Unlimited links for the full plan period",
        "",
    ),
    "payment_received": (
        "UTR received",
        "⏳ <b>Payment request received.</b>\nYour plan will be activated as soon as an admin approves it ✅",
        "",
    ),
    "payment_approved": (
        "Payment approved",
        "🎉 <b>Payment approved.</b> Your Premium plan is now active with unlimited links.",
        "",
    ),
    "payment_rejected": (
        "Payment rejected",
        "❌ <b>Payment rejected.</b> Please retry with a valid UTR or contact the admin.",
        "",
    ),
}


def _cast(kind, value: str):
    if kind is bool:
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if kind is int:
        return int(str(value).strip())
    return str(value).strip()


async def _all() -> Dict[str, str]:
    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(select(AutomationSettings).where(AutomationSettings.key.like("cfg:%") | AutomationSettings.key.like("msg:%")))
        ).scalars().all()
    return {r.key: (r.value or "") for r in rows}


async def get_config() -> Dict[str, Any]:
    env = get_settings()
    saved = await _all()
    out: Dict[str, Any] = {}
    for name, (kind, _) in CONFIG_FIELDS.items():
        raw_val = saved.get(f"cfg:{name}")
        try:
            out[name] = _cast(kind, raw_val) if raw_val not in (None, "") else getattr(env, name)
        except Exception:  # noqa: BLE001
            out[name] = getattr(env, name)
    return out


async def get_cfg(name: str):
    return (await get_config())[name]


async def set_config(values: Dict[str, Any]) -> None:
    async with AsyncSessionLocal() as s:
        for name, val in values.items():
            if name not in CONFIG_FIELDS:
                continue
            kind = CONFIG_FIELDS[name][0]
            text = ("1" if val else "0") if kind is bool else str(val if val is not None else "").strip()
            if kind is int:
                text = str(int(text))
            key = f"cfg:{name}"
            row = (await s.execute(select(AutomationSettings).where(AutomationSettings.key == key))).scalar_one_or_none()
            if row is None:
                row = AutomationSettings(key=key, value_type="string")
                s.add(row)
            row.value = text
        await s.commit()


async def get_messages() -> Dict[str, Dict[str, Any]]:
    saved = await _all()
    return {
        k: {"title": t, "default": d, "variables": v, "text": saved.get(f"msg:{k}") or d,
            "custom": bool(saved.get(f"msg:{k}"))}
        for k, (t, d, v) in MESSAGES.items()
    }


async def set_message(key: str, text: str | None) -> None:
    if key not in MESSAGES:
        raise KeyError(key)
    k = f"msg:{key}"
    async with AsyncSessionLocal() as s:
        row = (await s.execute(select(AutomationSettings).where(AutomationSettings.key == k))).scalar_one_or_none()
        if row is None:
            row = AutomationSettings(key=k, value_type="string")
            s.add(row)
        row.value = (text or "").strip()  # empty = back to default
        await s.commit()


async def render(key: str, **vars_: Any) -> str:
    """Template text with {placeholders} filled. Values are wrapped so small caps leave them alone."""
    saved = await _all()
    text = saved.get(f"msg:{key}") or MESSAGES[key][1]
    for name, val in vars_.items():
        text = text.replace("{" + name + "}", f"\x00{val}\x00")
    return text
