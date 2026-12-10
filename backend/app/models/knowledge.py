"""Verified product knowledge document ORM model (RAG / pgvector deferred)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.catalog import ProductConfiguration
    from app.models.provenance import ManufacturerSourceDocument


class ProductKnowledgeDocument(Base):
    """Curated, provenance-grounded text chunks for future RAG retrieval.

    Note: The `embedding` column (`VECTOR(384)` for `all-MiniLM-L6-v2`) is
    intentionally deferred until `pgvector` is installed in the RAG stage.
    """

    __tablename__ = "product_knowledge_documents"
    __table_args__ = (
        CheckConstraint(
            "doc_type IN ('spec_summary', 'use_case_notes', 'tradeoff_notes')",
            name="ck_product_knowledge_docs_doc_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    configuration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_configurations.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("manufacturer_source_documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    doc_type: Mapped[str] = mapped_column(String(50), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    configuration: Mapped[ProductConfiguration] = relationship(
        back_populates="knowledge_documents"
    )
    source_document: Mapped[ManufacturerSourceDocument | None] = relationship(
        back_populates="knowledge_documents"
    )
