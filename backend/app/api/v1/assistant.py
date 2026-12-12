"""Assistant recommendation endpoint backed by persistent conversations and LangGraph."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.rag.embeddings import EmbeddingProvider, SentenceTransformerEmbeddingProvider
from app.repositories.conversation import ConversationNotFoundError
from app.schemas.assistant import AssistantRecommendRequest, AssistantRecommendResponse
from app.services.conversations import run_conversational_recommendation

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
    summary="Run persistent multi-turn LangGraph recommendation workflow",
)
async def recommend_laptops(
    payload: AssistantRecommendRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AssistantRecommendResponse | JSONResponse:
    """Create or resume a conversation, filter verified laptops, and persist turns."""
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    embedding_provider = _get_embedding_provider(request)
    chat_model = _get_chat_model(request)
    try:
        response = await run_conversational_recommendation(
            db,
            query=payload.query,
            embedding_provider=embedding_provider,
            chat_model=chat_model,
            conversation_id=payload.conversation_id,
            request_id=payload.request_id,
            top_k=payload.top_k,
            exclude_stale=payload.exclude_stale,
            freshness_threshold_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS,
        )
        await db.commit()
        return response
    except ConversationNotFoundError:
        await db.rollback()
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": "Conversation not found."},
        )
    except (SQLAlchemyError, OSError):
        await db.rollback()
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "Database service is temporarily unavailable."},
        )
    except Exception:
        await db.rollback()
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Recommendation workflow failed."},
        )
