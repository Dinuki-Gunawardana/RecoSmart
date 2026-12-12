"""Pydantic schemas for the LangGraph recommendation assistant."""

from __future__ import annotations

import uuid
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
    model_name: str | None = None
    needs_clarification: bool
    clarification_questions: list[str] = Field(default_factory=list)
    constraints: ProductConstraints
    answer: str
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    comparison: dict[str, Any] | None = None
    rag_citations: list[dict[str, Any]] = Field(default_factory=list)
    tool_calls_made: list[str] = Field(default_factory=list)
