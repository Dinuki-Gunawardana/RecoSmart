"""Health check endpoint verifying app liveness, PostgreSQL, and pgvector status."""

from typing import Literal

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Structured health check response."""

    status: Literal["ok", "degraded"]
    app: Literal["running"]
    database: Literal["connected", "unavailable"]
    pgvector: Literal["enabled", "available_not_enabled", "not_installed", "unknown"]
    detail: str


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Check application, PostgreSQL, and pgvector readiness",
)
async def health_check(db: AsyncSession = Depends(get_db)) -> HealthResponse | JSONResponse:
    """Verify PostgreSQL connectivity and inspect pgvector extension availability."""
    try:
        await db.execute(text("SELECT 1"))
        enabled_res = await db.execute(
            text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
        )
        is_enabled = bool(enabled_res.scalar())

        if is_enabled:
            pgvector_status: Literal[
                "enabled", "available_not_enabled", "not_installed", "unknown"
            ] = "enabled"
            detail = "Application, PostgreSQL, and pgvector are operational."
        else:
            avail_res = await db.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector')"
                )
            )
            is_available = bool(avail_res.scalar())
            if is_available:
                pgvector_status = "available_not_enabled"
                detail = (
                    "PostgreSQL connected; pgvector is installed but not yet enabled "
                    "(deferred to RAG phase)."
                )
            else:
                pgvector_status = "not_installed"
                detail = (
                    "PostgreSQL connected; pgvector is not yet installed "
                    "(deferred to RAG phase)."
                )

        return HealthResponse(
            status="ok",
            app="running",
            database="connected",
            pgvector=pgvector_status,
            detail=detail,
        )
    except (SQLAlchemyError, OSError):
        payload = HealthResponse(
            status="degraded",
            app="running",
            database="unavailable",
            pgvector="unknown",
            detail="Database connectivity check failed.",
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )
