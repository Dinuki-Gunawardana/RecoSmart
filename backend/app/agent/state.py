"""LangGraph agent state definition for RecoSmart."""

from __future__ import annotations

from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from app.schemas.assistant import AssistantRecommendResponse, ProductConstraints


class RecoSmartAgentState(TypedDict):
    """Mutable graph state passed across LangGraph nodes."""

    messages: Annotated[list[AnyMessage], add_messages]
    conversation_id: str | None
    user_query: str
    top_k: int
    exclude_stale: bool
    previous_constraints: ProductConstraints | None
    prior_recommended_ids: list[str]
    resolved_reference_ids: list[str]
    reference_action: Literal["none", "inspect_or_compare", "alternatives"]
    constraints: ProductConstraints
    needs_clarification: bool
    clarification_questions: list[str]
    candidate_configs: list[dict[str, Any]]
    rag_evidence: list[dict[str, Any]]
    comparison_result: dict[str, Any] | None
    tool_calls_made: list[str]
    response_mode: Literal["llm_tool_calling", "deterministic_fallback"]
    model_name: str | None
    final_response: AssistantRecommendResponse | None
    error: str | None
