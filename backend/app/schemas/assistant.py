"""Pydantic schemas for the LangGraph recommendation assistant."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ProductConstraints(BaseModel):
    """Structured hardware and budget constraints extracted from a user query."""

    max_budget_lkr: float | None = Field(default=None, gt=0)
    min_ram_gb: int | None = Field(default=None, ge=1, le=512)
    min_storage_gb: int | None = Field(default=None, ge=16, le=16384)
    cpu_brand: str | None = None
    gpu_type: Literal["integrated", "dedicated"] | None = None
    manufacturer: str | None = None
    in_stock_only: bool = False
    exclude_stale: bool = True
    compare_requested: bool = False
    use_case_keywords: list[str] = Field(default_factory=list)


class AssistantRecommendRequest(BaseModel):
    """Request payload for POST /api/v1/assistant/recommend."""

    query: str = Field(..., min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = None
    request_id: str | None = Field(default=None, min_length=1, max_length=64)
    top_k: int = Field(default=5, ge=1, le=10)
    exclude_stale: bool = True


class AssistantRecommendResponse(BaseModel):
    """Structured response from RecoSmart's LangGraph recommendation agent."""

    conversation_id: str | None = None
    response_mode: Literal["llm_tool_calling", "deterministic_fallback"]
    provider_used: str | None = None
    failover_triggered: bool = False
    model_name: str | None = None
    needs_clarification: bool
    clarification_questions: list[str] = Field(default_factory=list)
    constraints: ProductConstraints
    answer: str
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    comparison: dict[str, Any] | None = None
    rag_citations: list[dict[str, Any]] = Field(default_factory=list)
    tool_calls_made: list[str] = Field(default_factory=list)


class ConversationMessageRequest(BaseModel):
    """Request payload for POST /api/v1/assistant/conversations/{conversation_id}/messages."""

    message: str = Field(..., min_length=1, max_length=2000)
    request_id: str | None = Field(default=None, min_length=1, max_length=64)
    top_k: int = Field(default=5, ge=1, le=10)
    exclude_stale: bool = True


class ConversationSummaryResponse(BaseModel):
    """Lightweight metadata for a conversation (excludes message contents)."""

    id: uuid.UUID
    pending_clarification: bool
    turn_count: int = 0
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    """Paginated list of local conversations in reverse chronological order."""

    items: list[ConversationSummaryResponse]
    total: int
    limit: int
    offset: int


class ConversationTurnResponse(BaseModel):
    """Single persisted user or assistant turn in a conversation."""

    id: uuid.UUID
    turn_index: int
    role: Literal["user", "assistant"]
    content: str
    response_mode: str | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    recommended_config_ids: list[str] = Field(default_factory=list)
    created_at: datetime


class ConversationDetailResponse(BaseModel):
    """Full conversation metadata and ordered chronological turns."""

    id: uuid.UUID
    active_constraints: dict[str, Any] = Field(default_factory=dict)
    last_recommended_config_ids: list[str] = Field(default_factory=list)
    pending_clarification: bool
    created_at: datetime
    updated_at: datetime
    turns: list[ConversationTurnResponse] = Field(default_factory=list)
