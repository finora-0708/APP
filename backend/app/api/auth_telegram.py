"""Telegram user account authentication endpoints (admin only in production)."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.telegram import TelegramClientManager

router = APIRouter()
_manager = None

def get_manager() -> TelegramClientManager:
    global _manager
    if _manager is None:
        _manager = TelegramClientManager()
    return _manager


class PhoneRequest(BaseModel):
    phone: str = Field(..., min_length=8, max_length=20, examples=["+919876543210"])


class OTPRequest(BaseModel):
    phone: str
    code: str = Field(..., min_length=4, max_length=10)


class PasswordRequest(BaseModel):
    phone: str
    password: str


@router.post("/login/start")
async def start_login(body: PhoneRequest, db: AsyncSession = Depends(get_db)):
    try:
        result = await get_manager().start_login(db, body.phone)
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/login/otp")
async def submit_otp(body: OTPRequest, db: AsyncSession = Depends(get_db)):
    try:
        result = await get_manager().submit_otp(db, body.phone, body.code)
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/login/2fa")
async def submit_2fa(body: PasswordRequest, db: AsyncSession = Depends(get_db)):
    try:
        result = await get_manager().submit_2fa(db, body.phone, body.password)
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/disconnect")
async def disconnect(db: AsyncSession = Depends(get_db)):
    try:
        return await get_manager().disconnect(db)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/status")
async def status(db: AsyncSession = Depends(get_db)):
    return await get_manager().get_status(db)
