"""Provenance ORM models: manufacturer source documents and field-level verification."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.catalog import Manufacturer, ProductConfiguration
    from app.models.knowledge import ProductKnowledgeDocument


class ManufacturerSourceDocument(Base):
    """Official manufacturer document consulted to verify specifications."""

    __tablename__ = "manufacturer_source_documents"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('official_psref', 'official_quickspecs', "
            "'official_spec_pdf', 'official_techspec_page', 'official_manual_pdf')",
            name="ck_manufacturer_source_docs_source_type",
        ),
        CheckConstraint(
            "document_scope IN ('exact_sku', 'family_platform')",
            name="ck_manufacturer_source_docs_scope",
        ),
        UniqueConstraint(
            "id",
            "manufacturer_id",
            name="uq_manufacturer_source_docs_id_manufacturer",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    manufacturer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("manufacturers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    document_title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    document_scope: Mapped[str] = mapped_column(String(30), nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    manufacturer: Mapped[Manufacturer] = relationship(back_populates="source_documents")
    provenance_records: Mapped[list[SpecificationProvenance]] = relationship(
        back_populates="source_document",
        overlaps="manufacturer,provenance_records",
    )
    knowledge_documents: Mapped[list[ProductKnowledgeDocument]] = relationship(
        back_populates="source_document"
    )


class SpecificationProvenance(Base):
    """Field-level verification and conflict tracking for a product configuration."""

    __tablename__ = "specification_provenance"
    __table_args__ = (
        ForeignKeyConstraint(
            ["configuration_id", "manufacturer_id"],
            ["product_configurations.id", "product_configurations.manufacturer_id"],
            ondelete="CASCADE",
            name="fk_spec_provenance_config_manufacturer",
        ),
        ForeignKeyConstraint(
            ["source_document_id", "manufacturer_id"],
            [
                "manufacturer_source_documents.id",
                "manufacturer_source_documents.manufacturer_id",
            ],
            ondelete="RESTRICT",
            name="fk_spec_provenance_doc_manufacturer",
        ),
        CheckConstraint(
            "verification_status IN ('verified', 'partial', 'unverified', "
            "'conflicting', 'deprecated')",
            name="ck_specification_provenance_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    manufacturer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("manufacturers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    configuration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    source_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    verification_status: Mapped[str] = mapped_column(String(30), nullable=False)
    verified_fields_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    conflicting_fields_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    verified_by: Mapped[str] = mapped_column(String(100), nullable=False)
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    conflict_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    configuration: Mapped[ProductConfiguration] = relationship(
        back_populates="provenance_records",
        overlaps="manufacturer,provenance_records,source_document",
    )
    source_document: Mapped[ManufacturerSourceDocument] = relationship(
        back_populates="provenance_records",
        overlaps="configuration,manufacturer,provenance_records",
    )
