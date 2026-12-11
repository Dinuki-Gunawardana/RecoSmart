"""Read-only LangChain tools exposing RecoSmart catalogue, comparison, and RAG."""

from __future__ import annotations

import json
import uuid
from typing import Any

from langchain_core.tools import BaseTool, tool
from sqlalchemy.ext.asyncio import AsyncSession

from app.rag.embeddings import EmbeddingProvider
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
        return json.dumps([it.to_dict() for it in items])

    @tool("get_laptop_details")
    async def get_laptop_details_tool(configuration_id: str) -> str:
        """Fetch provenance-masked specifications, citations, and Kapruka offers for one laptop."""
        try:
            cfg_uuid = uuid.UUID(configuration_id)
        except ValueError:
            return json.dumps({"error": f"Invalid configuration_id '{configuration_id}'."})

        detail = await svc_get_laptop_details(
            session, cfg_uuid, freshness_threshold_hours=freshness_threshold_hours
        )
        if detail is None:
            return json.dumps({"error": f"Eligible configuration '{configuration_id}' not found."})
        return json.dumps(detail.to_dict())

    @tool("compare_laptops")
    async def compare_laptops_tool(configuration_ids: list[str]) -> str:
        """Compare 2 to 4 eligible laptop configurations side-by-side with trade-offs."""
        try:
            uuids = [uuid.UUID(cid) for cid in configuration_ids]
            comparison = await svc_compare_laptops(
                session, uuids, freshness_threshold_hours=freshness_threshold_hours
            )
            return json.dumps(comparison)
        except (ValueError, LookupError) as exc:
            return json.dumps({"error": str(exc)})

    @tool("retrieve_product_knowledge")
    async def retrieve_product_knowledge_tool(
        query: str,
        configuration_ids: list[str] | None = None,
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

        retriever = RecoSmartVectorRetriever(
            session=session,
            embedding_provider=embedding_provider,
            top_k=top_k,
            configuration_ids=parsed_ids,
        )
        try:
            docs = await retriever.ainvoke(query)
        except RetrievalError as exc:
            return json.dumps({"error": str(exc)})

        payload: list[dict[str, Any]] = [
            {"content": doc.page_content, "metadata": doc.metadata} for doc in docs
        ]
        return json.dumps(payload)

    return [
        search_verified_laptops_tool,
        get_laptop_details_tool,
        compare_laptops_tool,
        retrieve_product_knowledge_tool,
    ]
