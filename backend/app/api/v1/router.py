"""API v1 router aggregation."""

from fastapi import APIRouter

from app.api.v1.admin import router as admin_router
from app.api.v1.assistant import router as assistant_router
from app.api.v1.health import router as health_router
from app.api.v1.offers import router as offers_router

api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(offers_router)
api_v1_router.include_router(admin_router)
api_v1_router.include_router(assistant_router)
