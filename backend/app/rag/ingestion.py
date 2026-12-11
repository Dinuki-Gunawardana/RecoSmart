"""Provenance-grounded knowledge document builder and idempotent ingestion service."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.catalog import ProductConfiguration, ProductSpecification
from app.models.knowledge import ProductKnowledgeDocument
from app.models.provenance import SpecificationProvenance
from app.rag.embeddings import EmbeddingError, EmbeddingProvider, EMBEDDING_DIMENSION
from app.services.provenance import (
    EffectiveProvenanceResult,
    compute_effective_verification_status,
)

VALID_DOC_TYPES: frozenset[str] = frozenset(
    {"spec_summary", "use_case_notes", "tradeoff_notes"}
)

_SPEC_LABELS: dict[str, str] = {
    "cpu_brand": "CPU Brand",
    "cpu_model": "CPU Model",
    "gpu_type": "GPU Type",
    "gpu_model": "GPU Model",
    "ram_gb": "RAM (GB)",
    "ram_type": "RAM Type",
    "max_ram_gb": "Max RAM (GB)",
    "storage_gb": "Storage (GB)",
    "storage_type": "Storage Type",
    "storage_slots": "Storage Slots",
    "display_size_in": "Display Size (in)",
    "display_resolution": "Display Resolution",
    "refresh_rate_hz": "Refresh Rate (Hz)",
    "panel_type": "Panel Type",
    "battery_wh": "Battery (Wh)",
    "weight_kg": "Weight (kg)",
    "os": "Operating System",
    "ports_summary": "Ports",
}


class IngestionError(ValueError):
    """Raised when a knowledge document fails validation or provenance rules."""


@dataclass(frozen=True)
class IngestionReport:
    """Summary counts from an idempotent catalogue ingestion run."""

    processed: int
    inserted: int
    updated: int
    skipped_ineligible: int


def build_verified_spec_summary(
    config: ProductConfiguration,
    spec: ProductSpecification | None,
    provenance_rows: list[SpecificationProvenance],
) -> tuple[str, dict[str, Any], uuid.UUID | None, EffectiveProvenanceResult]:
    """Build a strictly provenance-grounded spec summary for a configuration.

    Raises IngestionError if the configuration is unverified or conflicting.
    For partial configurations, only uncontested verified fields are included.
    """
    effective = compute_effective_verification_status(spec, provenance_rows)
    if not effective.eligible_for_discovery or spec is None:
        raise IngestionError(
            f"Configuration '{config.canonical_name}' has effective status "
            f"'{effective.effective_status}' and cannot be ingested into RAG."
        )

    manufacturer_name = config.manufacturer.name if config.manufacturer else "Unknown"
    family_name = config.family.family_name if config.family else "Unknown"

    lines: list[str] = [
        f"Laptop: {config.canonical_name}",
        f"Manufacturer: {manufacturer_name}",
        f"Product Family: {family_name}",
        f"Identifier ({config.identifier_type}): {config.manufacturer_sku}",
        f"Verification Status: {effective.effective_status}",
    ]
    if effective.effective_status == "partial":
        lines.append(
            "Note: Partially verified configuration. Only officially verified, "
            "non-conflicting specifications are listed below."
        )

    for field_name, label in _SPEC_LABELS.items():
        if field_name not in effective.verified_fields:
            continue
        value = getattr(spec, field_name, None)
        if value is not None:
            lines.append(f"{label}: {value}")

    active_sources = [
        row.source_document
        for row in provenance_rows
        if row.verification_status in {"verified", "partial"}
        and row.source_document is not None
    ]
    primary_source = active_sources[0] if active_sources else None
    source_urls = sorted({src.source_url for src in active_sources})

    metadata: dict[str, Any] = {
        "manufacturer": manufacturer_name,
        "family": family_name,
        "manufacturer_sku": config.manufacturer_sku,
        "identifier_type": config.identifier_type,
        "verification_status": effective.effective_status,
        "verified_fields": sorted(effective.verified_fields),
        "conflicting_fields": sorted(effective.conflicting_fields),
        "source_urls": source_urls,
        "source_title": primary_source.document_title if primary_source else None,
    }
    return (
        "\n".join(lines),
        metadata,
        primary_source.id if primary_source else None,
        effective,
    )


async def ingest_knowledge_document(
    session: AsyncSession,
    *,
    configuration_id: uuid.UUID,
    doc_type: str,
    content: str,
    embedding_provider: EmbeddingProvider,
    source_document_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> tuple[ProductKnowledgeDocument, bool]:
    """Embed and upsert a curated knowledge document by (configuration_id, doc_type).

    Returns (document, created) where created is True on insert and False on update.
    """
    if doc_type not in VALID_DOC_TYPES:
        raise IngestionError(f"Unsupported doc_type '{doc_type}'.")
    cleaned_content = content.strip()
    if not cleaned_content:
        raise IngestionError("Knowledge document content must not be empty.")

    cfg_res = await session.execute(
        select(ProductConfiguration)
        .options(
            selectinload(ProductConfiguration.specification),
            selectinload(ProductConfiguration.provenance_records),
        )
        .where(ProductConfiguration.id == configuration_id)
    )
    config = cfg_res.scalar_one_or_none()
    if config is None:
        raise IngestionError(f"ProductConfiguration '{configuration_id}' does not exist.")

    effective = compute_effective_verification_status(
        config.specification, list(config.provenance_records)
    )
    if not effective.eligible_for_discovery:
        raise IngestionError(
            f"Configuration '{configuration_id}' has status "
            f"'{effective.effective_status}' and is ineligible for RAG ingestion."
        )

    try:
        embedding = embedding_provider.embed_query(cleaned_content)
    except EmbeddingError:
        raise
    except Exception as exc:
        raise IngestionError("Failed to generate document embedding.") from exc

    if len(embedding) != EMBEDDING_DIMENSION:
        raise IngestionError(
            f"Embedding dimension mismatch: expected {EMBEDDING_DIMENSION}, got {len(embedding)}."
        )

    merged_metadata = dict(metadata or {})
    merged_metadata.setdefault("verification_status", effective.effective_status)
    merged_metadata.setdefault("verified_fields", sorted(effective.verified_fields))

    existing_res = await session.execute(
        select(ProductKnowledgeDocument).where(
            ProductKnowledgeDocument.configuration_id == configuration_id,
            ProductKnowledgeDocument.doc_type == doc_type,
        )
    )
    existing = existing_res.scalar_one_or_none()
    if existing is not None:
        existing.content = cleaned_content
        existing.metadata_json = merged_metadata
        existing.source_document_id = source_document_id
        existing.embedding = embedding
        await session.flush()
        return existing, False

    doc = ProductKnowledgeDocument(
        configuration_id=configuration_id,
        source_document_id=source_document_id,
        doc_type=doc_type,
        content=cleaned_content,
        metadata_json=merged_metadata,
        embedding=embedding,
    )
    session.add(doc)
    await session.flush()
    return doc, True


async def ingest_verified_catalogue_summaries(
    session: AsyncSession,
    embedding_provider: EmbeddingProvider,
) -> IngestionReport:
    """Idempotently ingest spec_summary documents for all eligible configurations."""
    stmt = select(ProductConfiguration).options(
        selectinload(ProductConfiguration.manufacturer),
        selectinload(ProductConfiguration.family),
        selectinload(ProductConfiguration.specification),
        selectinload(ProductConfiguration.provenance_records).selectinload(
            SpecificationProvenance.source_document
        ),
    )
    configs = (await session.execute(stmt)).scalars().all()

    processed = 0
    inserted = 0
    updated = 0
    skipped = 0

    for config in configs:
        processed += 1
        effective = compute_effective_verification_status(
            config.specification, list(config.provenance_records)
        )
        if not effective.eligible_for_discovery or config.specification is None:
            skipped += 1
            continue

        content, metadata, source_doc_id, _ = build_verified_spec_summary(
            config, config.specification, list(config.provenance_records)
        )
        _, created = await ingest_knowledge_document(
            session,
            configuration_id=config.id,
            doc_type="spec_summary",
            content=content,
            embedding_provider=embedding_provider,
            source_document_id=source_doc_id,
            metadata=metadata,
        )
        if created:
            inserted += 1
        else:
            updated += 1

    return IngestionReport(
        processed=processed,
        inserted=inserted,
        updated=updated,
        skipped_ineligible=skipped,
    )
