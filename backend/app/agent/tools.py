"""Read-only LangChain tools exposing RecoSmart catalogue, comparison, and RAG."""

from __future__ import annotations

import json
import uuid
from typing import Any

from langchain_core.tools import BaseTool, tool
from sqlalchemy.ext.asyncio import AsyncSession

from app.rag.embeddings import EmbeddingProvider
from app.rag.ingestion import VALID_DOC_TYPES
from app.rag.retriever import RecoSmartVectorRetriever, RetrievalError
from app.services.products import (
    compare_laptops as svc_compare_laptops,
    get_laptop_details as svc_get_laptop_details,
    search_verified_laptops as svc_search_verified_laptops,
)


def build_agent_tools(
    session: AsyncSession,
    embedding_provider: EmbeddingProvider,
    *,
    freshness_threshold_hours: int = 24,
) -> list[BaseTool]:
    """Create read-only LangChain tools bound to the active DB session and embedder."""
    # Tracks the exact configuration IDs that passed search_verified_laptops in this run
    # so retrieve_product_knowledge can never bypass structured filtering.
    eligible_config_ids: list[str] | None = None
    # Per-run cache prevents duplicate DB/RAG tool execution across provider failover.
    tool_cache: dict[str, str] = {}

    def _cache_key(tool_name: str, payload: dict[str, Any]) -> str:
        return f"{tool_name}:{json.dumps(payload, sort_keys=True, default=str)}"

    @tool("search_verified_laptops")
    async def search_verified_laptops_tool(
        max_budget_lkr: float | None = None,
        min_ram_gb: int | None = None,
        min_storage_gb: int | None = None,
        cpu_brand: str | None = None,
        gpu_type: str | None = None,
        manufacturer: str | None = None,
        in_stock_only: bool = False,
        exclude_stale: bool = True,
        limit: int = 10,
    ) -> str:
        """Search verified/partial laptop configurations using strict SQL constraints.

        Never returns unverified or conflicting configurations, and never treats
        semantic similarity as proof of a hard constraint.
        """
        nonlocal eligible_config_ids
        key = _cache_key(
            "search_verified_laptops",
            {
                "max_budget_lkr": max_budget_lkr,
                "min_ram_gb": min_ram_gb,
                "min_storage_gb": min_storage_gb,
                "cpu_brand": cpu_brand,
                "gpu_type": gpu_type,
                "manufacturer": manufacturer,
                "in_stock_only": in_stock_only,
                "exclude_stale": exclude_stale,
                "limit": limit,
            },
        )
        if key in tool_cache:
            cached_items = json.loads(tool_cache[key])
            eligible_config_ids = [it["configuration_id"] for it in cached_items]
            return tool_cache[key]

        items = await svc_search_verified_laptops(
            session,
            max_budget_lkr=max_budget_lkr,
            min_ram_gb=min_ram_gb,
            min_storage_gb=min_storage_gb,
            cpu_brand=cpu_brand,
            gpu_type=gpu_type,
            manufacturer=manufacturer,
            in_stock_only=in_stock_only,
            exclude_stale=exclude_stale,
            freshness_threshold_hours=freshness_threshold_hours,
            limit=limit,
        )
        eligible_config_ids = [it.configuration_id for it in items]
        result_str = json.dumps([it.to_dict() for it in items])
        tool_cache[key] = result_str
        return result_str

    @tool("get_laptop_details")
    async def get_laptop_details_tool(configuration_id: str) -> str:
        """Fetch provenance-masked specifications, citations, and Kapruka offers for one laptop."""
        try:
            cfg_uuid = uuid.UUID(configuration_id)
        except ValueError:
            return json.dumps({"error": f"Invalid configuration_id '{configuration_id}'."})

        key = _cache_key("get_laptop_details", {"configuration_id": str(cfg_uuid)})
        if key in tool_cache:
            return tool_cache[key]

        detail = await svc_get_laptop_details(
            session, cfg_uuid, freshness_threshold_hours=freshness_threshold_hours
        )
        if detail is None:
            return json.dumps({"error": f"Eligible configuration '{configuration_id}' not found."})
        result_str = json.dumps(detail.to_dict())
        tool_cache[key] = result_str
        return result_str

    @tool("compare_laptops")
    async def compare_laptops_tool(configuration_ids: list[str]) -> str:
        """Compare 2 to 4 eligible laptop configurations side-by-side with trade-offs."""
        key = _cache_key("compare_laptops", {"configuration_ids": configuration_ids})
        if key in tool_cache:
            return tool_cache[key]
        try:
            uuids = [uuid.UUID(cid) for cid in configuration_ids]
            comparison = await svc_compare_laptops(
                session, uuids, freshness_threshold_hours=freshness_threshold_hours
            )
            result_str = json.dumps(comparison)
            tool_cache[key] = result_str
            return result_str
        except (ValueError, LookupError) as exc:
            return json.dumps({"error": str(exc)})

    @tool("retrieve_product_knowledge")
    async def retrieve_product_knowledge_tool(
        query: str,
        configuration_ids: list[str] | None = None,
        doc_types: list[str] | None = None,
        top_k: int = 5,
    ) -> str:
        """Retrieve semantic product knowledge via pgvector scoped to eligible configurations."""
        if eligible_config_ids is None:
            return json.dumps(
                {
                    "error": (
                        "Structured catalogue filtering (search_verified_laptops) "
                        "must be executed before retrieve_product_knowledge."
                    )
                }
            )
        if not eligible_config_ids:
            return json.dumps([])

        if doc_types is not None:
            invalid_types = [dt for dt in doc_types if dt not in VALID_DOC_TYPES]
            if invalid_types:
                return json.dumps(
                    {"error": f"Unsupported doc_types: {', '.join(invalid_types)}"}
                )

        allowed_set = set(eligible_config_ids)
        if configuration_ids is not None:
            if any(cid not in allowed_set for cid in configuration_ids):
                return json.dumps(
                    {
                        "error": (
                            "Requested configuration_ids are outside the eligible "
                            "filtered candidate set."
                        )
                    }
                )
            target_ids = configuration_ids
        else:
            target_ids = eligible_config_ids

        try:
            parsed_ids = [uuid.UUID(cid) for cid in target_ids]
        except ValueError:
            return json.dumps({"error": "Invalid configuration_id in configuration_ids."})

        bounded_top_k = max(1, min(int(top_k), 8))
        key = _cache_key(
            "retrieve_product_knowledge",
            {
                "query": query,
                "configuration_ids": target_ids,
                "doc_types": doc_types,
                "top_k": bounded_top_k,
            },
        )
        if key in tool_cache:
            return tool_cache[key]

        retriever = RecoSmartVectorRetriever(
            session=session,
            embedding_provider=embedding_provider,
            top_k=bounded_top_k,
            configuration_ids=parsed_ids,
            doc_types=doc_types,
        )
        try:
            docs = await retriever.ainvoke(query)
        except RetrievalError as exc:
            return json.dumps({"error": str(exc)})

        # Compact metadata to reduce LLM token consumption while preserving provenance
        payload: list[dict[str, Any]] = [
            {
                "content": doc.page_content,
                "metadata": {
                    "configuration_id": doc.metadata.get("configuration_id"),
                    "canonical_name": doc.metadata.get("canonical_name"),
                    "doc_type": doc.metadata.get("doc_type"),
                    "verification_status": doc.metadata.get("verification_status"),
                    "is_partial": doc.metadata.get("is_partial"),
                    "source_title": doc.metadata.get("source_title"),
                    "source_url": doc.metadata.get("source_url"),
                    "cosine_distance": doc.metadata.get("cosine_distance"),
                },
            }
            for doc in docs
        ]
        result_str = json.dumps(payload)
        tool_cache[key] = result_str
        return result_str

    return [
        search_verified_laptops_tool,
        get_laptop_details_tool,
        compare_laptops_tool,
        retrieve_product_knowledge_tool,
    ]
