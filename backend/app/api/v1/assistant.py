"""Assistant recommendation and conversational REST endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm import ConfiguredLLMProvider
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.rag.embeddings import EmbeddingProvider, SentenceTransformerEmbeddingProvider
from app.repositories.conversation import ConversationNotFoundError
from app.schemas.assistant import (
    AssistantRecommendRequest,
    AssistantRecommendResponse,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationMessageRequest,
    ConversationSummaryResponse,
)
from app.services.conversations import (
    create_conversation_record,
    delete_conversation_record,
    get_conversation_detail,
    list_conversation_summaries,
    run_conversational_recommendation,
)

router = APIRouter(prefix="/assistant", tags=["assistant"])


def _get_embedding_provider(request: Request) -> EmbeddingProvider:
    provider = getattr(request.app.state, "embedding_provider", None)
    if provider is None:
        provider = SentenceTransformerEmbeddingProvider()
        request.app.state.embedding_provider = provider
    return provider


def _get_chat_model(request: Request) -> BaseChatModel | None:
    return getattr(request.app.state, "chat_model", None)


def _get_llm_providers(request: Request) -> list[ConfiguredLLMProvider] | None:
    return getattr(request.app.state, "llm_providers", None)


def _db_unavailable_response() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Database service is temporarily unavailable."},
    )


def _not_found_response() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": "Conversation not found."},
    )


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
            providers=None if chat_model is not None else _get_llm_providers(request),
            conversation_id=payload.conversation_id,
            request_id=payload.request_id,
            top_k=payload.top_k,
            exclude_stale=payload.exclude_stale,
            freshness_threshold_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS,
            max_history_messages=settings.LLM_MAX_HISTORY_MESSAGES,
            max_iterations=settings.LLM_MAX_AGENT_ITERATIONS,
        )
        await db.commit()
        return response
    except ConversationNotFoundError:
        await db.rollback()
        return _not_found_response()
    except (SQLAlchemyError, OSError):
        await db.rollback()
        return _db_unavailable_response()
    except Exception:
        await db.rollback()
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Recommendation workflow failed."},
        )


@router.post(
    "/conversations",
    response_model=ConversationSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new conversation",
)
async def create_conversation(
    db: AsyncSession = Depends(get_db),
) -> ConversationSummaryResponse | JSONResponse:
    """Create an empty conversation and return its ID and metadata."""
    try:
        summary = await create_conversation_record(db)
        await db.commit()
        return summary
    except (SQLAlchemyError, OSError):
        await db.rollback()
        return _db_unavailable_response()


@router.get(
    "/conversations",
    response_model=ConversationListResponse,
    summary="List local conversations in reverse chronological order",
)
async def list_conversations(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> ConversationListResponse | JSONResponse:
    """Return paginated conversation metadata without message contents."""
    try:
        return await list_conversation_summaries(db, limit=limit, offset=offset)
    except (SQLAlchemyError, OSError):
        return _db_unavailable_response()


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
    summary="Retrieve conversation metadata and chronological message history",
)
async def get_conversation(
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> ConversationDetailResponse | JSONResponse:
    """Return a single conversation and its ordered turns."""
    try:
        return await get_conversation_detail(db, conversation_id)
    except ConversationNotFoundError:
        return _not_found_response()
    except (SQLAlchemyError, OSError):
        return _db_unavailable_response()


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=AssistantRecommendResponse,
    summary="Send a message to an existing conversation",
)
async def send_conversation_message(
    conversation_id: uuid.UUID,
    payload: ConversationMessageRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AssistantRecommendResponse | JSONResponse:
    """Append a user turn, run LangGraph with prior context, and persist the reply."""
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    embedding_provider = _get_embedding_provider(request)
    chat_model = _get_chat_model(request)
    try:
        response = await run_conversational_recommendation(
            db,
            query=payload.message,
            embedding_provider=embedding_provider,
            chat_model=chat_model,
            providers=None if chat_model is not None else _get_llm_providers(request),
            conversation_id=conversation_id,
            request_id=payload.request_id,
            top_k=payload.top_k,
            exclude_stale=payload.exclude_stale,
            freshness_threshold_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS,
            max_history_messages=settings.LLM_MAX_HISTORY_MESSAGES,
            max_iterations=settings.LLM_MAX_AGENT_ITERATIONS,
        )
        await db.commit()
        return response
    except ConversationNotFoundError:
        await db.rollback()
        return _not_found_response()
    except (SQLAlchemyError, OSError):
        await db.rollback()
        return _db_unavailable_response()
    except Exception:
        await db.rollback()
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Recommendation workflow failed."},
        )


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation and its turns",
)
async def delete_conversation(
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Delete the specified conversation and cascade-delete its turns."""
    try:
        await delete_conversation_record(db, conversation_id)
        await db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except ConversationNotFoundError:
        await db.rollback()
        return _not_found_response()
    except (SQLAlchemyError, OSError):
        await db.rollback()
        return _db_unavailable_response()
