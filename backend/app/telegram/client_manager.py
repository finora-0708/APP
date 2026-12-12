"""Telethon client manager for the connected user account.

Session strings are encrypted at rest. Never exposed via API or Admin Bot.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon.errors import (
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession

from app.core.config import get_settings
from app.core.encryption import get_encryptor
from app.core.logging import get_logger
from app.models.telegram_account import TelegramAccount

logger = get_logger(__name__)


class TelegramClientManager:
    """Manages a single active Telethon client for the platform user account."""

    _instance: "Optional[TelegramClientManager]" = None

    def __new__(cls):
        # One shared manager: two Telethon clients on the same session get the
        # session killed by Telegram (AuthKeyDuplicated -> forced logout).
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self.settings = get_settings()
        self.encryptor = get_encryptor(
            self.settings.telegram_session_encryption_key
            or self.settings.database_encryption_key
        )
        self._client: Optional[TelegramClient] = None
        self._phone: Optional[str] = None
        self._phone_code_hash: Optional[str] = None
        self._lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected()

    async def _get_or_create_account(
        self, session: AsyncSession, phone: str
    ) -> TelegramAccount:
        result = await session.execute(
            select(TelegramAccount).where(TelegramAccount.phone_number == phone)
        )
        account = result.scalar_one_or_none()
        if account is None:
            account = TelegramAccount(phone_number=phone, status="disconnected")
            session.add(account)
            await session.flush()
        return account

    async def start_login(self, session: AsyncSession, phone: str) -> Dict[str, Any]:
        """Send OTP to the given phone number."""
        async with self._lock:
            if not self.settings.telegram_api_id or not self.settings.telegram_api_hash:
                raise RuntimeError("TELEGRAM_API_ID / TELEGRAM_API_HASH not configured")

            account = await self._get_or_create_account(session, phone)
            account.status = "pending_otp"
            account.last_error = None
            await session.flush()

            # Fresh client for login
            client = TelegramClient(
                StringSession(),
                self.settings.telegram_api_id,
                self.settings.telegram_api_hash,
            )
            await client.connect()

            try:
                result = await client.send_code_request(phone)
                self._phone = phone
                self._phone_code_hash = result.phone_code_hash
                self._client = client  # keep open until code is submitted
                logger.info("otp_sent", phone=phone[-4:].rjust(len(phone), "*"))
                return {
                    "status": "otp_sent",
                    "phone": phone,
                    "message": "OTP sent. Submit the code next.",
                }
            except Exception as exc:
                account.status = "error"
                account.last_error = str(exc)
                await session.flush()
                await client.disconnect()
                self._client = None
                logger.error("otp_send_failed", error=str(exc))
                raise

    async def submit_otp(
        self, session: AsyncSession, phone: str, code: str
    ) -> Dict[str, Any]:
        """Submit the OTP code. May require 2FA password next."""
        async with self._lock:
            if self._client is None or self._phone != phone or not self._phone_code_hash:
                raise RuntimeError("No pending OTP login for this phone. Call start_login first.")

            account = await self._get_or_create_account(session, phone)

            try:
                await self._client.sign_in(
                    phone, code, phone_code_hash=self._phone_code_hash
                )
            except SessionPasswordNeededError:
                account.status = "pending_2fa"
                await session.flush()
                return {
                    "status": "2fa_required",
                    "message": "Two-step verification password required.",
                }
            except (PhoneCodeInvalidError, PhoneCodeExpiredError) as exc:
                account.status = "error"
                account.last_error = str(exc)
                await session.flush()
                raise
            except Exception as exc:
                account.status = "error"
                account.last_error = str(exc)
                await session.flush()
                raise

            return await self._finalize_login(session, account)

    async def submit_2fa(
        self, session: AsyncSession, phone: str, password: str
    ) -> Dict[str, Any]:
        """Submit 2FA password."""
        async with self._lock:
            if self._client is None or self._phone != phone:
                raise RuntimeError("No pending 2FA login. Start login again.")

            account = await self._get_or_create_account(session, phone)

            try:
                await self._client.sign_in(password=password)
            except Exception as exc:
                account.status = "error"
                account.last_error = str(exc)
                await session.flush()
                raise

            return await self._finalize_login(session, account)

    async def _finalize_login(
        self, session: AsyncSession, account: TelegramAccount
    ) -> Dict[str, Any]:
        """Save encrypted session and mark connected."""
        me = await self._client.get_me()
        session_string = self._client.session.save()

        encrypted = self.encryptor.encrypt_string(session_string)

        account.encrypted_session = encrypted
        account.user_id = me.id
        account.username = me.username
        account.first_name = me.first_name
        account.status = "connected"
        account.is_active = True
        account.connected_at = datetime.now(timezone.utc)
        account.last_used_at = datetime.now(timezone.utc)
        account.last_error = None
        await session.flush()

        # Deactivate other accounts
        result = await session.execute(
            select(TelegramAccount).where(
                TelegramAccount.id != account.id, TelegramAccount.is_active == True  # noqa: E712
            )
        )
        for other in result.scalars().all():
            other.is_active = False

        self._phone = None
        self._phone_code_hash = None

        logger.info("telegram_account_connected", user_id=me.id, username=me.username)
        return {
            "status": "connected",
            "user_id": me.id,
            "username": me.username,
            "first_name": me.first_name,
        }

    async def disconnect(self, session: AsyncSession) -> Dict[str, Any]:
        """Disconnect and clear active session from memory (DB keeps encrypted copy)."""
        async with self._lock:
            if self._client:
                await self._client.disconnect()
                self._client = None

            result = await session.execute(
                select(TelegramAccount).where(TelegramAccount.is_active == True)  # noqa: E712
            )
            account = result.scalar_one_or_none()
            if account:
                account.status = "disconnected"
                account.is_active = False
                await session.flush()

            return {"status": "disconnected"}

    async def ensure_connected(self, session: AsyncSession) -> TelegramClient:
        """Load active encrypted session and return a connected client."""
        async with self._lock:
            if self._client and self._client.is_connected():
                return self._client

            result = await session.execute(
                select(TelegramAccount).where(TelegramAccount.is_active == True)  # noqa: E712
            )
            account = result.scalar_one_or_none()
            if not account or not account.encrypted_session:
                raise RuntimeError("No active Telegram account connected")

            session_string = self.encryptor.decrypt_string(account.encrypted_session)
            client = TelegramClient(
                StringSession(session_string),
                self.settings.telegram_api_id,
                self.settings.telegram_api_hash,
            )
            await client.connect()
            if not await client.is_user_authorized():
                account.status = "error"
                account.last_error = "Session no longer authorized"
                account.is_active = False
                await session.flush()
                raise RuntimeError("Telegram session is no longer authorized. Re-login required.")

            self._client = client
            account.last_used_at = datetime.now(timezone.utc)
            account.status = "connected"
            await session.flush()
            return client

    async def get_status(self, session: AsyncSession) -> Dict[str, Any]:
        result = await session.execute(
            select(TelegramAccount).where(TelegramAccount.is_active == True)  # noqa: E712
        )
        account = result.scalar_one_or_none()
        if not account:
            # Fallback: latest account
            result = await session.execute(
                select(TelegramAccount).order_by(TelegramAccount.updated_at.desc()).limit(1)
            )
            account = result.scalar_one_or_none()

        if not account:
            return {"status": "none", "connected": False}

        return {
            "status": account.status,
            "connected": account.is_active and account.status == "connected",
            "phone": account.phone_number[-4:].rjust(len(account.phone_number), "*")
            if account.phone_number
            else None,
            "user_id": account.user_id,
            "username": account.username,
            "first_name": account.first_name,
            "connected_at": account.connected_at.isoformat() if account.connected_at else None,
            "last_error": account.last_error,
        }
