"""LangChain-compatible pgvector retrieval service for verified product knowledge."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from langchain_core.callbacks import (
    AsyncCallbackManagerForRetrieverRun,
    CallbackManagerForRetrieverRun,
)
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.catalog import Manufacturer, ProductConfiguration
from app.models.knowledge import ProductKnowledgeDocument
from app.models.provenance import SpecificationProvenance
from app.rag.embeddings import EmbeddingError, EmbeddingProvider
from app.services.provenance import compute_effective_verification_status


class RetrievalError(RuntimeError):
    """Raised when vector retrieval fails due to invalid input or database errors."""


@dataclass(frozen=True)
class RetrievedKnowledgeItem:
    """Structured retrieval result with cosine distance and provenance metadata."""

    document_id: uuid.UUID
    configuration_id: uuid.UUID
    canonical_name: str
    manufacturer: str
    doc_type: str
    verification_status: str
    content: str
    cosine_distance: float
    source_title: str | None
    source_url: str | None
    metadata: dict[str, Any]


class RecoSmartVectorRetriever(BaseRetriever):
    """LangChain BaseRetriever backed by PostgreSQL + pgvector cosine similarity."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    session: AsyncSession
    embedding_provider: EmbeddingProvider
    top_k: int = 5
    configuration_ids: list[uuid.UUID] | None = None
    doc_types: list[str] | None = None
    manufacturer_name: str | None = None
    max_distance: float | None = None

    def _get_relevant_documents(
        self,
        query: str,
        *,
        run_manager: CallbackManagerForRetrieverRun,
    ) -> list[Document]:
        raise NotImplementedError(
            "RecoSmartVectorRetriever is async-only; use ainvoke() or retrieve()."
        )

    async def _aget_relevant_documents(
        self,
        query: str,
        *,
        run_manager: AsyncCallbackManagerForRetrieverRun,
    ) -> list[Document]:
        items = await self.retrieve(query)
        return [
            Document(
                page_content=item.content,
                metadata={
                    "document_id": str(item.document_id),
                    "configuration_id": str(item.configuration_id),
                    "canonical_name": item.canonical_name,
                    "manufacturer": item.manufacturer,
                    "doc_type": item.doc_type,
                    "verification_status": item.verification_status,
                    "is_partial": item.verification_status == "partial",
                    "cosine_distance": item.cosine_distance,
                    "source_title": item.source_title,
                    "source_url": item.source_url,
                    **item.metadata,
                },
            )
            for item in items
        ]

    async def retrieve(self, query: str) -> list[RetrievedKnowledgeItem]:
        """Embed the query and return top-k eligible documents ranked by cosine distance."""
        cleaned = query.strip()
        if not cleaned:
            raise RetrievalError("Search query must not be empty.")
        if self.top_k < 1:
            raise RetrievalError("top_k must be at least 1.")

        try:
            query_embedding = self.embedding_provider.embed_query(cleaned)
        except EmbeddingError as exc:
            raise RetrievalError(f"Failed to embed query: {exc}") from exc

        distance_expr = ProductKnowledgeDocument.embedding.cosine_distance(
            query_embedding
        ).label("cosine_distance")

        stmt = (
            select(ProductKnowledgeDocument, distance_expr)
            .join(
                ProductConfiguration,
                ProductKnowledgeDocument.configuration_id == ProductConfiguration.id,
            )
            .join(
                Manufacturer,
                ProductConfiguration.manufacturer_id == Manufacturer.id,
            )
            .options(
                selectinload(ProductKnowledgeDocument.source_document),
                selectinload(ProductKnowledgeDocument.configuration).selectinload(
                    ProductConfiguration.manufacturer
                ),
                selectinload(ProductKnowledgeDocument.configuration).selectinload(
                    ProductConfiguration.specification
                ),
                selectinload(ProductKnowledgeDocument.configuration).selectinload(
                    ProductConfiguration.provenance_records
                ),
            )
            .where(ProductKnowledgeDocument.embedding.is_not(None))
        )

        if self.configuration_ids is not None:
            if not self.configuration_ids:
                return []
            stmt = stmt.where(
                ProductKnowledgeDocument.configuration_id.in_(self.configuration_ids)
            )
        if self.doc_types:
            stmt = stmt.where(ProductKnowledgeDocument.doc_type.in_(self.doc_types))
        if self.manufacturer_name:
            stmt = stmt.where(Manufacturer.name.ilike(self.manufacturer_name.strip()))
        if self.max_distance is not None:
            stmt = stmt.where(distance_expr <= self.max_distance)

        stmt = stmt.order_by(distance_expr.asc()).limit(self.top_k)

        try:
            rows = (await self.session.execute(stmt)).all()
        except SQLAlchemyError as exc:
            raise RetrievalError("Vector retrieval query failed.") from exc

        results: list[RetrievedKnowledgeItem] = []
        for doc, dist in rows:
            config = doc.configuration
            effective = compute_effective_verification_status(
                config.specification, list(config.provenance_records)
            )
            if not effective.eligible_for_discovery:
                continue

            source_doc = doc.source_document
            results.append(
                RetrievedKnowledgeItem(
                    document_id=doc.id,
                    configuration_id=config.id,
                    canonical_name=config.canonical_name,
                    manufacturer=config.manufacturer.name if config.manufacturer else "Unknown",
                    doc_type=doc.doc_type,
                    verification_status=effective.effective_status,
                    content=doc.content,
                    cosine_distance=float(dist),
                    source_title=source_doc.document_title if source_doc else None,
                    source_url=source_doc.source_url if source_doc else None,
                    metadata=dict(doc.metadata_json or {}),
                )
            )
        return results
