"""Service layer coordinating persistent conversations with the LangGraph agent."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import run_recommendation_agent
from app.agent.llm import ConfiguredLLMProvider
from app.rag.embeddings import EmbeddingProvider
from app.repositories.conversation import ConversationRepository
from app.schemas.assistant import (
    AssistantRecommendResponse,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationSummaryResponse,
    ConversationTurnResponse,
    ProductConstraints,
)


async def run_conversational_recommendation(
    session: AsyncSession,
    *,
    query: str,
    embedding_provider: EmbeddingProvider,
    chat_model: BaseChatModel | None = None,
    providers: Sequence[ConfiguredLLMProvider] | None = None,
    conversation_id: uuid.UUID | None = None,
    request_id: str | None = None,
    top_k: int = 5,
    exclude_stale: bool = True,
    freshness_threshold_hours: int = 24,
    max_history_messages: int = 8,
    max_iterations: int = 8,
) -> AssistantRecommendResponse:
    """Load/create conversation state, run LangGraph, and persist turns atomically."""
    repo = ConversationRepository(session)

    if conversation_id is not None:
        conv = await repo.get_conversation(conversation_id, for_update=True)
        if request_id is not None:
            existing_user, existing_assistant = await repo.find_turns_by_request_id(
                conv.id, request_id
            )
            if existing_user is not None and existing_assistant is not None:
                return AssistantRecommendResponse(
                    conversation_id=str(conv.id),
                    response_mode=(
                        existing_assistant.response_mode  # type: ignore[arg-type]
                        or "deterministic_fallback"
                    ),
                    model_name=None,
                    needs_clarification=conv.pending_clarification,
                    clarification_questions=[],
                    constraints=ProductConstraints.model_validate(
                        existing_assistant.constraints_json or {}
                    ),
                    answer=existing_assistant.content,
                    recommendations=[],
                    comparison=conv.last_comparison_json,
                    rag_citations=[],
                    tool_calls_made=[],
                )

        prior_messages: list[BaseMessage] = [
            HumanMessage(content=t.content)
            if t.role == "user"
            else AIMessage(content=t.content)
            for t in conv.turns
        ]
        previous_constraints = (
            ProductConstraints.model_validate(conv.active_constraints_json)
            if conv.active_constraints_json
            else None
        )
        prior_recommended_ids = list(conv.last_recommended_config_ids_json or [])
    else:
        conv = await repo.create_conversation()
        prior_messages = []
        previous_constraints = None
        prior_recommended_ids = []

    response = await run_recommendation_agent(
        session,
        query=query,
        embedding_provider=embedding_provider,
        chat_model=chat_model,
        providers=providers,
        top_k=top_k,
        exclude_stale=exclude_stale,
        freshness_threshold_hours=freshness_threshold_hours,
        conversation_id=str(conv.id),
        prior_messages=prior_messages,
        previous_constraints=previous_constraints,
        prior_recommended_ids=prior_recommended_ids,
        max_history_messages=max_history_messages,
        max_iterations=max_iterations,
    )

    recommended_ids = [
        str(rec["configuration_id"])
        for rec in response.recommendations
        if isinstance(rec, dict) and rec.get("configuration_id")
    ]
    await repo.record_turn_pair(
        conv,
        user_content=query,
        assistant_content=response.answer,
        request_id=request_id,
        response_mode=response.response_mode,
        active_constraints_json=response.constraints.model_dump(mode="json"),
        recommended_config_ids=recommended_ids,
        comparison_json=response.comparison,
        pending_clarification=response.needs_clarification,
    )
    return response


async def create_conversation_record(
    session: AsyncSession,
) -> ConversationSummaryResponse:
    """Create a new empty conversation and return its summary metadata."""
    repo = ConversationRepository(session)
    conv = await repo.create_conversation()
    return ConversationSummaryResponse(
        id=conv.id,
        pending_clarification=conv.pending_clarification,
        turn_count=0,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


async def get_conversation_detail(
    session: AsyncSession,
    conversation_id: uuid.UUID,
) -> ConversationDetailResponse:
    """Retrieve conversation metadata and turns in chronological order."""
    repo = ConversationRepository(session)
    conv = await repo.get_conversation(conversation_id)
    turns = [
        ConversationTurnResponse(
            id=t.id,
            turn_index=t.turn_index,
            role=t.role,  # type: ignore[arg-type]
            content=t.content,
            response_mode=t.response_mode,
            constraints=dict(t.constraints_json or {}),
            recommended_config_ids=list(t.recommended_config_ids_json or []),
            created_at=t.created_at,
        )
        for t in sorted(conv.turns, key=lambda item: item.turn_index)
    ]
    return ConversationDetailResponse(
        id=conv.id,
        active_constraints=dict(conv.active_constraints_json or {}),
        last_recommended_config_ids=list(conv.last_recommended_config_ids_json or []),
        pending_clarification=conv.pending_clarification,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        turns=turns,
    )


async def list_conversation_summaries(
    session: AsyncSession,
    *,
    limit: int = 20,
    offset: int = 0,
) -> ConversationListResponse:
    """List local conversations in reverse chronological order with pagination."""
    repo = ConversationRepository(session)
    rows, total = await repo.list_conversations(limit=limit, offset=offset)
    items = [
        ConversationSummaryResponse(
            id=conv.id,
            pending_clarification=conv.pending_clarification,
            turn_count=turn_count,
            created_at=conv.created_at,
            updated_at=conv.updated_at,
        )
        for conv, turn_count in rows
    ]
    return ConversationListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


async def delete_conversation_record(
    session: AsyncSession,
    conversation_id: uuid.UUID,
) -> None:
    """Delete a conversation and cascade-delete its turns."""
    repo = ConversationRepository(session)
    await repo.delete_conversation(conversation_id)
