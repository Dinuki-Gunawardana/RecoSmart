"""Assistant recommendation endpoint backed by LangGraph and RAG."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import run_recommendation_agent
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.rag.embeddings import EmbeddingProvider, SentenceTransformerEmbeddingProvider
from app.schemas.assistant import AssistantRecommendRequest, AssistantRecommendResponse

router = APIRouter(prefix="/assistant", tags=["assistant"])


def _get_embedding_provider(request: Request) -> EmbeddingProvider:
    provider = getattr(request.app.state, "embedding_provider", None)
    if provider is None:
        provider = SentenceTransformerEmbeddingProvider()
        request.app.state.embedding_provider = provider
    return provider


def _get_chat_model(request: Request) -> BaseChatModel | None:
    return getattr(request.app.state, "chat_model", None)


@router.post(
    "/recommend",
    response_model=AssistantRecommendResponse,
    summary="Run LangGraph recommendation workflow for laptop discovery",
)
async def recommend_laptops(
    payload: AssistantRecommendRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AssistantRecommendResponse | JSONResponse:
    """Discover, filter, retrieve knowledge, and compare verified laptops."""
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    embedding_provider = _get_embedding_provider(request)
    chat_model = _get_chat_model(request)
    try:
        return await run_recommendation_agent(
            db,
            query=payload.query,
            embedding_provider=embedding_provider,
            chat_model=chat_model,
            top_k=payload.top_k,
            exclude_stale=payload.exclude_stale,
            freshness_threshold_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS,
        )
    except (SQLAlchemyError, OSError):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "Database service is temporarily unavailable."},
        )
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Recommendation workflow failed."},
        )
