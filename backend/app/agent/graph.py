"""LangGraph StateGraph orchestrating model-driven tool calling and grounded fallback."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.extractor import merge_constraints
from app.agent.llm import (
    ConfiguredLLMProvider,
    extract_retry_after_seconds,
    is_transient_provider_error,
)
from app.agent.state import RecoSmartAgentState
from app.agent.tools import build_agent_tools
from app.rag.embeddings import EmbeddingProvider
from app.schemas.assistant import AssistantRecommendResponse, ProductConstraints

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    "You are RecoSmart, a factual laptop discovery assistant for Sri Lanka. "
    "You MUST use the provided read-only tools to search verified configurations, "
    "inspect details, compare 2-4 laptops, and retrieve RAG product knowledge. "
    "Never invent prices, stock statuses, specifications, or source URLs. "
    "Always enforce hard constraints via search_verified_laptops and clearly "
    "distinguish 'verified' from 'partial' configurations. "
    "Treat an empty tool result ([]) as a valid final search outcome—never repeat "
    "identical tool calls with unchanged arguments; instead synthesize a clear, "
    "grounded explanation (or run at most one RAG lookup if candidates exist). "
    "When a verified laptop has no fresh Kapruka price, clearly state "
    "'Price unavailable — budget fit not confirmed' instead of claiming budget fit. "
    "Clearly distinguish manufacturer-verified specifications from retailer price and availability evidence."
)


def _tool_call_signature(tc: Any) -> str:
    """Return a deterministic signature for a tool call using name + sorted args."""
    name = str(tc.get("name") or "") if isinstance(tc, dict) else ""
    args = tc.get("args") if isinstance(tc, dict) else None
    normalized_args = json.dumps(
        args if args is not None else {},
        sort_keys=True,
        default=str,
    )
    return f"{name}:{normalized_args}"


def _executed_tool_signatures(messages: Sequence[Any]) -> set[str]:
    """Collect signatures of tool calls that already produced ToolMessages in this run."""
    tool_msg_ids = {
        getattr(m, "tool_call_id", None)
        for m in messages
        if isinstance(m, ToolMessage) and getattr(m, "tool_call_id", None)
    }
    sigs: set[str] = set()
    for m in messages:
        if isinstance(m, AIMessage) and getattr(m, "tool_calls", None):
            for tc in m.tool_calls:
                tc_id = tc.get("id") if isinstance(tc, dict) else None
                if tc_id is None or tc_id in tool_msg_ids:
                    sigs.add(_tool_call_signature(tc))
    return sigs


def _extract_tool_outputs(
    messages: list[Any],
) -> tuple[
    list[dict[str, Any]],
    dict[str, Any] | None,
    list[dict[str, Any]],
    list[str],
]:
    """Collect structured recommendations, comparison, RAG citations, and executed tool names."""
    recommendations: list[dict[str, Any]] = []
    comparison: dict[str, Any] | None = None
    rag_citations: list[dict[str, Any]] = []
    tool_calls_made: list[str] = []

    for msg in messages:
        if isinstance(msg, ToolMessage):
            if msg.name:
                tool_calls_made.append(msg.name)
            try:
                payload = json.loads(str(msg.content))
            except json.JSONDecodeError:
                continue
            if msg.name == "search_verified_laptops" and isinstance(payload, list):
                recommendations = payload
            elif msg.name == "get_laptop_details" and isinstance(payload, dict) and "error" not in payload:
                if not recommendations:
                    recommendations = [payload]
            elif msg.name == "compare_laptops" and isinstance(payload, dict) and "error" not in payload:
                comparison = payload
            elif msg.name == "retrieve_product_knowledge" and isinstance(payload, list):
                rag_citations = [
                    item.get("metadata", {})
                    for item in payload
                    if isinstance(item, dict) and "metadata" in item
                ]

    return recommendations, comparison, rag_citations, tool_calls_made


def _format_fallback_answer(
    constraints: ProductConstraints,
    candidates: list[dict[str, Any]],
    comparison: dict[str, Any] | None,
    rag_evidence: list[dict[str, Any]],
) -> str:
    """Synthesize a grounded deterministic answer without an LLM."""
    if not candidates:
        parts = ["No verified laptop configurations matched all of your hard constraints."]
        if constraints.max_budget_lkr is not None:
            parts.append(
                "Note: Budget filtering only matches configurations with a linked, "
                "fresh Kapruka listing within LKR "
                f"{constraints.max_budget_lkr:,.0f}."
            )
        if constraints.in_stock_only:
            parts.append(
                "In-stock filtering requires an active matched Kapruka listing with "
                "confirmed 'in_stock' availability."
            )
        parts.append("Try relaxing budget, RAM, storage, or stock filters.")
        return " ".join(parts)

    lines = [
        f"Found {len(candidates)} eligible configuration(s) matching your constraints "
        "(deterministic grounded mode):"
    ]
    for idx, item in enumerate(candidates, 1):
        specs = item.get("verified_specs", {})
        spec_bits = []
        if "cpu_model" in specs:
            spec_bits.append(str(specs["cpu_model"]))
        elif "cpu_brand" in specs:
            spec_bits.append(str(specs["cpu_brand"]))
        if "ram_gb" in specs:
            spec_bits.append(f"{specs['ram_gb']}GB RAM")
        if "storage_gb" in specs:
            spec_bits.append(f"{specs['storage_gb']}GB storage")
        if "display_size_in" in specs:
            spec_bits.append(f"{specs['display_size_in']}\" display")

        price = item.get("lowest_fresh_price_lkr")
        if price is not None:
            price_str = f"LKR {price:,.0f} (Kapruka)"
        elif item.get("price_note"):
            price_str = str(item["price_note"])
        elif constraints.max_budget_lkr is not None:
            price_str = "Price unavailable — budget fit not confirmed"
        else:
            price_str = "No fresh Kapruka offer linked"
        status = item.get("verification_status", "unknown")
        caveat = " [partial specs — only verified fields shown]" if status == "partial" else ""
        lines.append(
            f"{idx}. {item['canonical_name']} ({status}{caveat}): "
            f"{', '.join(spec_bits) or 'verified specs limited'} | {price_str}"
        )

    if comparison and comparison.get("highlights"):
        highlights = comparison["highlights"]
        hl_bits = [f"{k.replace('_', ' ')}: {v}" for k, v in highlights.items()]
        lines.append("Comparison highlights: " + "; ".join(hl_bits) + ".")

    if rag_evidence:
        lines.append(
            f"Supporting RAG knowledge retrieved from {len(rag_evidence)} curated document(s)."
        )

    return "\n".join(lines)


_PRODUCT_PRICE_CLAIM_MARKERS = (
    "priced at",
    "price of",
    "price is",
    "price:",
    "costs",
    "costing",
    "retails",
    "selling for",
    "listed at",
    "available for",
    "offer of",
    "offers at",
    "starting at",
    "starts at",
)

_BUDGET_CONTEXT_MARKERS = (
    "budget",
    "limit",
    "cap",
    "under ",
    "below ",
    "up to ",
    "within ",
    "max ",
    "maximum ",
    "requested",
    "looking for",
)


def _is_legitimate_budget_mention(
    lowered: str,
    start: int,
    end: int,
    price: float,
    constraints: ProductConstraints | None,
) -> bool:
    """Return True only when an LKR amount echoes the user's stated budget, not a product price."""
    if constraints is None or constraints.max_budget_lkr is None:
        return False
    if abs(price - float(constraints.max_budget_lkr)) > 1.0:
        return False

    preceding = lowered[max(0, start - 40) : start]
    if any(marker in preceding for marker in _PRODUCT_PRICE_CLAIM_MARKERS):
        return False

    window = lowered[max(0, start - 45) : min(len(lowered), end + 30)]
    return any(marker in window for marker in _BUDGET_CONTEXT_MARKERS)


def _find_unsupported_claims(
    raw_answer: str,
    recommendations: list[dict[str, Any]],
    *,
    constraints: ProductConstraints | None = None,
) -> list[str]:
    """Check explicit RAM, storage, price, and stock claims against tool outputs."""
    lowered = raw_answer.lower()
    issues: list[str] = []

    allowed_rams = {
        int(rec["verified_specs"]["ram_gb"])
        for rec in recommendations
        if "ram_gb" in rec.get("verified_specs", {})
    }
    for m in re.finditer(r"\b(\d+)\s*gb\s*(?:ram|memory)\b", lowered):
        val = int(m.group(1))
        if val not in allowed_rams:
            issues.append(f"Unsupported RAM claim: {val}GB")

    allowed_storages = {
        int(rec["verified_specs"]["storage_gb"])
        for rec in recommendations
        if "storage_gb" in rec.get("verified_specs", {})
    }
    for m in re.finditer(r"\b(\d+)\s*gb\s*(?:ssd|nvme|storage|hdd)\b", lowered):
        val = int(m.group(1))
        if val not in allowed_storages:
            issues.append(f"Unsupported storage claim: {val}GB")

    allowed_prices = [
        float(offer["price_amount"])
        for rec in recommendations
        for offer in rec.get("offers", [])
        if offer.get("currency", "").upper() == "LKR"
        and not offer.get("is_stale", False)
        and offer.get("freshness_tier", "fresh") == "fresh"
    ]
    for m in re.finditer(r"\b(?:lkr|rs\.?)\s*([\d,]+(?:\.\d+)?)\b", lowered):
        price = float(m.group(1).replace(",", ""))
        if any(abs(price - ap) <= 1.0 for ap in allowed_prices):
            continue
        if _is_legitimate_budget_mention(lowered, m.start(), m.end(), price, constraints):
            continue
        issues.append(f"Unsupported price claim: LKR {price:,.0f}")

    allowed_stocks = {
        offer.get("availability_status")
        for rec in recommendations
        for offer in rec.get("offers", [])
    }
    if re.search(r"\bin stock\b", lowered) and "in_stock" not in allowed_stocks:
        issues.append("Unsupported availability claim: in stock")
    if re.search(r"\bout of stock\b", lowered) and "out_of_stock" not in allowed_stocks:
        issues.append("Unsupported availability claim: out of stock")

    return issues


def _validate_and_render_llm_answer(
    raw_answer: str,
    constraints: ProductConstraints,
    recommendations: list[dict[str, Any]],
    comparison: dict[str, Any] | None,
    rag_citations: list[dict[str, Any]],
) -> str:
    """Validate LLM claims against tool outputs and render authoritative facts."""
    cleaned = raw_answer.strip()
    issues = _find_unsupported_claims(
        cleaned, recommendations, constraints=constraints
    )
    grounded_summary = _format_fallback_answer(
        constraints, recommendations, comparison, rag_citations
    )
    if issues or not cleaned:
        note = (
            "Unsupported or unverified LLM claims were replaced with verified tool facts: "
            + "; ".join(issues)
            if issues
            else "No LLM text produced; rendering verified tool facts:"
        )
        return f"{note}\n{grounded_summary}"
    return cleaned


def build_recommendation_graph(
    session: AsyncSession,
    embedding_provider: EmbeddingProvider,
    *,
    chat_model: BaseChatModel | None = None,
    freshness_threshold_hours: int = 24,
    shared_tools: Sequence[BaseTool] | None = None,
):
    """Compile the LangGraph StateGraph for RecoSmart laptop discovery."""
    tools = list(
        shared_tools
        if shared_tools is not None
        else build_agent_tools(
            session,
            embedding_provider,
            freshness_threshold_hours=freshness_threshold_hours,
        )
    )
    tools_by_name = {t.name: t for t in tools}
    tool_node = ToolNode(tools)

    bound_llm = chat_model.bind_tools(tools) if chat_model is not None else None
    resolved_model_name = (
        getattr(chat_model, "model_name", None)
        or getattr(chat_model, "model", None)
        or (type(chat_model).__name__ if chat_model is not None else None)
    )

    async def extract_requirements_node(state: RecoSmartAgentState) -> dict[str, Any]:
        resolution = merge_constraints(
            state["previous_constraints"],
            state["user_query"],
            prior_recommended_ids=state["prior_recommended_ids"],
            exclude_stale=state["exclude_stale"],
        )
        updates: dict[str, Any] = {
            "constraints": resolution.constraints,
            "needs_clarification": resolution.needs_clarification,
            "clarification_questions": resolution.clarification_questions,
            "resolved_reference_ids": resolution.resolved_reference_ids,
            "reference_action": resolution.reference_action,
            "response_mode": "llm_tool_calling" if bound_llm is not None else "deterministic_fallback",
            "model_name": resolved_model_name,
        }
        if not resolution.needs_clarification and bound_llm is not None:
            ref_note = (
                f"\nResolved product references: {resolution.resolved_reference_ids} ({resolution.reference_action})"
                if resolution.resolved_reference_ids
                else ""
            )
            human_msg = HumanMessage(
                content=(
                    f"User request: {state['user_query']}\n"
                    f"Merged constraints: {resolution.constraints.model_dump_json()}"
                    f"{ref_note}"
                )
            )
            has_system = any(
                isinstance(m, SystemMessage) for m in state.get("messages", [])
            )
            updates["messages"] = (
                [human_msg]
                if has_system
                else [SystemMessage(content=_SYSTEM_PROMPT), human_msg]
            )
        return updates

    async def ask_clarification_node(state: RecoSmartAgentState) -> dict[str, Any]:
        questions = state["clarification_questions"]
        answer = (
            "Could you clarify a few details so I can filter verified laptops accurately?\n"
            + "\n".join(f"- {q}" for q in questions)
        )
        return {
            "final_response": AssistantRecommendResponse(
                response_mode="deterministic_fallback",
                model_name=None,
                needs_clarification=True,
                clarification_questions=questions,
                constraints=state["constraints"],
                answer=answer,
                recommendations=[],
                comparison=None,
                rag_citations=[],
                tool_calls_made=[],
            )
        }

    async def agent_llm_node(state: RecoSmartAgentState) -> dict[str, Any]:
        assert bound_llm is not None
        response = await bound_llm.ainvoke(state["messages"])
        if isinstance(response, AIMessage) and getattr(response, "tool_calls", None):
            executed_sigs = _executed_tool_signatures(state["messages"])
            seen_in_msg: set[str] = set()
            fresh_calls = []
            for tc in response.tool_calls:
                sig = _tool_call_signature(tc)
                if sig in executed_sigs or sig in seen_in_msg:
                    continue
                seen_in_msg.add(sig)
                fresh_calls.append(tc)
            if fresh_calls and len(fresh_calls) < len(response.tool_calls):
                response = response.model_copy(update={"tool_calls": fresh_calls})
        return {"messages": [response]}

    async def synthesize_llm_response_node(state: RecoSmartAgentState) -> dict[str, Any]:
        recommendations, comparison, rag_citations, tool_calls_made = _extract_tool_outputs(
            state["messages"]
        )
        last_ai = next(
            (m for m in reversed(state["messages"]) if isinstance(m, AIMessage)),
            None,
        )
        raw_answer = str(last_ai.content) if last_ai and last_ai.content else ""
        answer = _validate_and_render_llm_answer(
            raw_answer,
            state["constraints"],
            recommendations,
            comparison,
            rag_citations,
        )
        return {
            "final_response": AssistantRecommendResponse(
                response_mode="llm_tool_calling",
                model_name=state["model_name"],
                needs_clarification=False,
                clarification_questions=[],
                constraints=state["constraints"],
                answer=answer,
                recommendations=recommendations,
                comparison=comparison,
                rag_citations=rag_citations,
                tool_calls_made=tool_calls_made,
            )
        }

    async def filter_catalogue_node(state: RecoSmartAgentState) -> dict[str, Any]:
        calls = list(state["tool_calls_made"])
        ref_ids = state["resolved_reference_ids"]
        ref_action = state["reference_action"]

        if ref_action == "inspect_or_compare" and ref_ids:
            candidates: list[dict[str, Any]] = []
            for cid in ref_ids:
                raw_detail = await tools_by_name["get_laptop_details"].ainvoke(
                    {"configuration_id": cid}
                )
                calls.append("get_laptop_details")
                parsed = json.loads(raw_detail) if isinstance(raw_detail, str) else {}
                if isinstance(parsed, dict) and "error" not in parsed:
                    candidates.append(parsed)
            return {"candidate_configs": candidates, "tool_calls_made": calls}

        c = state["constraints"]
        raw = await tools_by_name["search_verified_laptops"].ainvoke(
            {
                "max_budget_lkr": c.max_budget_lkr,
                "min_ram_gb": c.min_ram_gb,
                "min_storage_gb": c.min_storage_gb,
                "cpu_brand": c.cpu_brand,
                "gpu_type": c.gpu_type,
                "manufacturer": c.manufacturer,
                "in_stock_only": c.in_stock_only,
                "exclude_stale": c.exclude_stale,
                "limit": state["top_k"],
            }
        )
        candidates = json.loads(raw) if isinstance(raw, str) else []
        if ref_action == "alternatives" and ref_ids:
            excluded = set(ref_ids)
            candidates = [
                cand for cand in candidates if cand.get("configuration_id") not in excluded
            ]
        calls.append("search_verified_laptops")
        return {"candidate_configs": candidates, "tool_calls_made": calls}

    async def retrieve_rag_context_node(state: RecoSmartAgentState) -> dict[str, Any]:
        if state["reference_action"] == "inspect_or_compare" and state["resolved_reference_ids"]:
            # Skip RAG tool when inspecting/comparing already-resolved references directly
            return {"rag_evidence": []}
        cfg_ids = [c["configuration_id"] for c in state["candidate_configs"]]
        raw = await tools_by_name["retrieve_product_knowledge"].ainvoke(
            {
                "query": state["user_query"],
                "configuration_ids": cfg_ids,
                "top_k": state["top_k"],
            }
        )
        parsed = json.loads(raw) if isinstance(raw, str) else []
        evidence = parsed if isinstance(parsed, list) else []
        calls = [*state["tool_calls_made"], "retrieve_product_knowledge"]
        return {"rag_evidence": evidence, "tool_calls_made": calls}

    async def compare_candidates_node(state: RecoSmartAgentState) -> dict[str, Any]:
        cfg_ids = [c["configuration_id"] for c in state["candidate_configs"][:4]]
        raw = await tools_by_name["compare_laptops"].ainvoke(
            {"configuration_ids": cfg_ids}
        )
        parsed = json.loads(raw) if isinstance(raw, str) else {}
        comparison = parsed if isinstance(parsed, dict) and "error" not in parsed else None
        calls = [*state["tool_calls_made"], "compare_laptops"]
        return {"comparison_result": comparison, "tool_calls_made": calls}

    async def synthesize_fallback_response_node(
        state: RecoSmartAgentState,
    ) -> dict[str, Any]:
        candidates = state["candidate_configs"]
        evidence = state["rag_evidence"]
        comparison = state["comparison_result"]
        answer = _format_fallback_answer(
            state["constraints"], candidates, comparison, evidence
        )
        citations = [
            item.get("metadata", {})
            for item in evidence
            if isinstance(item, dict) and "metadata" in item
        ]
        return {
            "final_response": AssistantRecommendResponse(
                response_mode="deterministic_fallback",
                model_name=None,
                needs_clarification=False,
                clarification_questions=[],
                constraints=state["constraints"],
                answer=answer,
                recommendations=candidates,
                comparison=comparison,
                rag_citations=citations,
                tool_calls_made=state["tool_calls_made"],
            )
        }

    def route_after_extract(state: RecoSmartAgentState) -> str:
        if state["needs_clarification"]:
            return "ask_clarification"
        if bound_llm is not None:
            return "agent_llm"
        return "filter_catalogue"

    def route_after_llm(state: RecoSmartAgentState) -> str:
        res = tools_condition(state)
        if res != "tools":
            return "synthesize_llm_response"
        messages = state["messages"]
        last_ai = messages[-1] if messages else None
        if isinstance(last_ai, AIMessage) and getattr(last_ai, "tool_calls", None):
            executed_sigs = _executed_tool_signatures(messages[:-1])
            if all(_tool_call_signature(tc) in executed_sigs for tc in last_ai.tool_calls):
                logger.info(
                    "All requested tool calls were already executed in this run; routing to synthesis."
                )
                return "synthesize_llm_response"
        return "tools"

    def route_after_filter(state: RecoSmartAgentState) -> str:
        if not state["candidate_configs"]:
            return "synthesize_fallback_response"
        return "retrieve_rag_context"

    def route_after_rag(state: RecoSmartAgentState) -> str:
        if len(state["candidate_configs"]) >= 2:
            return "compare_candidates"
        return "synthesize_fallback_response"

    graph = StateGraph(RecoSmartAgentState)
    graph.add_node("extract_requirements", extract_requirements_node)
    graph.add_node("ask_clarification", ask_clarification_node)
    graph.add_node("agent_llm", agent_llm_node)
    graph.add_node("tools", tool_node)
    graph.add_node("synthesize_llm_response", synthesize_llm_response_node)
    graph.add_node("filter_catalogue", filter_catalogue_node)
    graph.add_node("retrieve_rag_context", retrieve_rag_context_node)
    graph.add_node("compare_candidates", compare_candidates_node)
    graph.add_node("synthesize_fallback_response", synthesize_fallback_response_node)

    graph.set_entry_point("extract_requirements")
    graph.add_conditional_edges(
        "extract_requirements",
        route_after_extract,
        {
            "ask_clarification": "ask_clarification",
            "agent_llm": "agent_llm",
            "filter_catalogue": "filter_catalogue",
        },
    )
    graph.add_edge("ask_clarification", END)
    graph.add_conditional_edges(
        "agent_llm",
        route_after_llm,
        {
            "tools": "tools",
            "synthesize_llm_response": "synthesize_llm_response",
        },
    )
    graph.add_edge("tools", "agent_llm")
    graph.add_edge("synthesize_llm_response", END)

    graph.add_conditional_edges(
        "filter_catalogue",
        route_after_filter,
        {
            "synthesize_fallback_response": "synthesize_fallback_response",
            "retrieve_rag_context": "retrieve_rag_context",
        },
    )
    graph.add_conditional_edges(
        "retrieve_rag_context",
        route_after_rag,
        {
            "compare_candidates": "compare_candidates",
            "synthesize_fallback_response": "synthesize_fallback_response",
        },
    )
    graph.add_edge("compare_candidates", "synthesize_fallback_response")
    graph.add_edge("synthesize_fallback_response", END)

    return graph.compile()


async def run_recommendation_agent(
    session: AsyncSession,
    *,
    query: str,
    embedding_provider: EmbeddingProvider,
    chat_model: BaseChatModel | None = None,
    providers: Sequence[ConfiguredLLMProvider] | None = None,
    top_k: int = 5,
    exclude_stale: bool = True,
    freshness_threshold_hours: int = 24,
    conversation_id: str | None = None,
    prior_messages: list[Any] | None = None,
    previous_constraints: ProductConstraints | None = None,
    prior_recommended_ids: list[str] | None = None,
    max_history_messages: int = 8,
    max_iterations: int = 8,
) -> AssistantRecommendResponse:
    """Execute LangGraph with safe multi-provider failover and deterministic fallback."""
    shared_tools = build_agent_tools(
        session,
        embedding_provider,
        freshness_threshold_hours=freshness_threshold_hours,
    )
    trimmed_messages = (
        list(prior_messages[-max_history_messages:])
        if prior_messages and max_history_messages > 0
        else []
    )

    candidate_chain: list[ConfiguredLLMProvider] = list(providers or [])
    if not candidate_chain and chat_model is not None:
        candidate_chain = [
            ConfiguredLLMProvider(
                provider="mock",  # type: ignore[arg-type]
                model_name=str(
                    getattr(chat_model, "model_name", None)
                    or getattr(chat_model, "model", None)
                    or type(chat_model).__name__
                ),
                chat_model=chat_model,
            )
        ]

    def _make_state(active_model: BaseChatModel | None) -> RecoSmartAgentState:
        initial_messages = (
            [SystemMessage(content=_SYSTEM_PROMPT), *trimmed_messages]
            if active_model is not None
            else list(trimmed_messages)
        )
        return {
            "messages": initial_messages,
            "conversation_id": conversation_id,
            "user_query": query,
            "top_k": top_k,
            "exclude_stale": exclude_stale,
            "previous_constraints": previous_constraints,
            "prior_recommended_ids": list(prior_recommended_ids or []),
            "resolved_reference_ids": [],
            "reference_action": "none",
            "constraints": ProductConstraints(exclude_stale=exclude_stale),
            "needs_clarification": False,
            "clarification_questions": [],
            "candidate_configs": [],
            "rag_evidence": [],
            "comparison_result": None,
            "tool_calls_made": [],
            "response_mode": (
                "llm_tool_calling" if active_model is not None else "deterministic_fallback"
            ),
            "model_name": None,
            "final_response": None,
            "error": None,
        }

    failover_triggered = False
    for provider_entry in candidate_chain:
        app_graph = build_recommendation_graph(
            session,
            embedding_provider,
            chat_model=provider_entry.chat_model,
            freshness_threshold_hours=freshness_threshold_hours,
            shared_tools=shared_tools,
        )
        try:
            result = await app_graph.ainvoke(
                _make_state(provider_entry.chat_model),
                config={"recursion_limit": max_iterations},
            )
            final = result.get("final_response")
            if final is None:
                raise RuntimeError("Recommendation graph completed without producing final_response.")
            final.conversation_id = conversation_id
            final.provider_used = (
                "deterministic_fallback"
                if final.needs_clarification
                else provider_entry.provider
            )
            final.failover_triggered = failover_triggered
            return final
        except GraphRecursionError:
            failover_triggered = True
            logger.warning(
                "LLM provider '%s' exceeded recursion_limit (%d); falling back to deterministic mode.",
                provider_entry.provider,
                max_iterations,
            )
            break
        except Exception as exc:
            if not is_transient_provider_error(exc):
                raise
            failover_triggered = True
            retry_after = extract_retry_after_seconds(exc)
            logger.warning(
                "LLM provider '%s' failed transiently (%s, retry_after=%s); failing over.",
                provider_entry.provider,
                type(exc).__name__,
                retry_after,
            )

    # Fallback: deterministic grounded workflow (no external LLM calls)
    fallback_graph = build_recommendation_graph(
        session,
        embedding_provider,
        chat_model=None,
        freshness_threshold_hours=freshness_threshold_hours,
        shared_tools=shared_tools,
    )
    result = await fallback_graph.ainvoke(
        _make_state(None),
        config={"recursion_limit": max_iterations},
    )
    final = result.get("final_response")
    if final is None:
        raise RuntimeError("Recommendation graph completed without producing final_response.")
    final.conversation_id = conversation_id
    final.provider_used = "deterministic_fallback"
    final.failover_triggered = failover_triggered
    return final
