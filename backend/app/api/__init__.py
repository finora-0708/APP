"""API routers."""

from fastapi import APIRouter

from app.api import health, auth_telegram, admin, payments, automation_api

router = APIRouter()
router.include_router(health.router, tags=["health"])
router.include_router(auth_telegram.router, prefix="/telegram", tags=["telegram-auth"])
router.include_router(admin.router, prefix="/admin", tags=["admin"])
router.include_router(payments.router, prefix="/billing", tags=["billing"])
router.include_router(automation_api.router, prefix="/automation", tags=["automation"])
