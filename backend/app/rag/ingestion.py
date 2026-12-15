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


def _extract_verified_guidance_context(
    config: ProductConfiguration,
    spec: ProductSpecification | None,
    provenance_rows: list[SpecificationProvenance],
    *,
    doc_type: str,
) -> tuple[
    ProductSpecification,
    dict[str, Any],
    uuid.UUID | None,
    str,
    str,
    list[str],
    str | None,
]:
    """Validate strictly verified status and build shared provenance metadata."""
    effective = compute_effective_verification_status(spec, provenance_rows)
    if effective.effective_status != "verified" or spec is None:
        raise IngestionError(
            f"Configuration '{config.canonical_name}' has effective status "
            f"'{effective.effective_status}' and is not eligible for {doc_type}."
        )

    manufacturer_name = config.manufacturer.name if config.manufacturer else "Unknown"
    family_name = config.family.family_name if config.family else "Unknown"
    active_sources = [
        row.source_document
        for row in provenance_rows
        if row.verification_status == "verified" and row.source_document is not None
    ]
    primary_source = active_sources[0] if active_sources else None
    source_urls = sorted({src.source_url for src in active_sources})
    source_title = primary_source.document_title if primary_source else None

    metadata: dict[str, Any] = {
        "manufacturer": manufacturer_name,
        "family": family_name,
        "manufacturer_sku": config.manufacturer_sku,
        "identifier_type": config.identifier_type,
        "verification_status": effective.effective_status,
        "verified_fields": sorted(effective.verified_fields),
        "conflicting_fields": sorted(effective.conflicting_fields),
        "source_urls": source_urls,
        "source_title": source_title,
        "grounding_policy": "manufacturer_verified_only",
    }
    return (
        spec,
        metadata,
        primary_source.id if primary_source else None,
        manufacturer_name,
        family_name,
        source_urls,
        source_title,
    )


def _format_ports_summary(ports_json: dict[str, Any] | None) -> str | None:
    if not ports_json:
        return None
    parts = [f"{k}: {v}" for k, v in ports_json.items()]
    return ", ".join(parts)


def _list_undocumented_fields(spec: ProductSpecification) -> list[str]:
    checks: list[tuple[str, Any]] = [
        ("GPU", spec.gpu_type or spec.gpu_model),
        ("RAM upgradeability", spec.ram_upgradable),
        ("max RAM", spec.max_ram_gb),
        ("storage slots", spec.storage_slots),
        ("display panel type", spec.display_panel),
        ("display refresh rate", spec.display_refresh_hz),
        ("battery capacity (Wh)", spec.battery_wh),
        ("weight (kg)", spec.weight_kg),
        ("operating system", spec.os_installed),
        ("ports", spec.ports_json),
    ]
    return [label for label, val in checks if val is None]


def build_use_case_notes(
    config: ProductConfiguration,
    spec: ProductSpecification | None,
    provenance_rows: list[SpecificationProvenance],
) -> tuple[str, dict[str, Any], uuid.UUID | None]:
    """Build strictly manufacturer-grounded use_case_notes for a verified config."""
    (
        verified_spec,
        metadata,
        source_doc_id,
        manufacturer_name,
        family_name,
        source_urls,
        source_title,
    ) = _extract_verified_guidance_context(
        config, spec, provenance_rows, doc_type="use_case_notes"
    )

    lines: list[str] = [
        f"Use-Case Notes: {config.canonical_name}",
        f"Manufacturer: {manufacturer_name}",
        f"Product Family: {family_name}",
        f"Identifier ({config.identifier_type}): {config.manufacturer_sku}",
        "Verification Status: verified",
    ]
    if source_title or source_urls:
        lines.append(
            f"Official Source: {source_title or 'Manufacturer Documentation'} "
            f"({', '.join(source_urls) if source_urls else 'N/A'})"
        )

    lines.append("Verified Hardware Profile:")
    lines.append(
        f"- CPU: {verified_spec.cpu_brand} {verified_spec.cpu_model}"
        + (
            f" ({verified_spec.cpu_generation})"
            if verified_spec.cpu_generation
            else ""
        )
    )
    if verified_spec.gpu_model or verified_spec.gpu_type:
        gpu_desc = verified_spec.gpu_model or verified_spec.gpu_type
        if verified_spec.gpu_model and verified_spec.gpu_type:
            gpu_desc = f"{verified_spec.gpu_model} ({verified_spec.gpu_type})"
        lines.append(f"- GPU: {gpu_desc}")
    lines.append(
        f"- Memory: {verified_spec.ram_gb}GB"
        + (f" {verified_spec.ram_type}" if verified_spec.ram_type else "")
        + (
            f" (upgradable up to {verified_spec.max_ram_gb}GB)"
            if verified_spec.ram_upgradable is True and verified_spec.max_ram_gb
            else (
                " (not upgradable)"
                if verified_spec.ram_upgradable is False
                else ""
            )
        )
    )
    lines.append(
        f"- Storage: {verified_spec.storage_gb}GB"
        + (f" {verified_spec.storage_type}" if verified_spec.storage_type else "")
        + (
            f" ({verified_spec.storage_slots} slot(s))"
            if verified_spec.storage_slots is not None
            else ""
        )
    )
    display_parts = [
        f'{verified_spec.display_size_in}"' if verified_spec.display_size_in else None,
        verified_spec.display_resolution,
        verified_spec.display_panel,
        f"{verified_spec.display_refresh_hz}Hz"
        if verified_spec.display_refresh_hz
        else None,
    ]
    lines.append(
        "- Display: " + " ".join(part for part in display_parts if part)
    )
    if verified_spec.battery_wh is not None:
        lines.append(f"- Battery: {verified_spec.battery_wh}Wh")
    if verified_spec.weight_kg is not None:
        lines.append(f"- Weight: {verified_spec.weight_kg} kg")
    if verified_spec.os_installed:
        lines.append(f"- OS: {verified_spec.os_installed}")
    ports_summary = _format_ports_summary(verified_spec.ports_json)
    if ports_summary:
        lines.append(f"- Ports: {ports_summary}")

    lines.append("Technical interpretation based on verified specs:")
    is_dedicated = verified_spec.gpu_type == "dedicated"
    if is_dedicated:
        lines.append(
            f"- Suitable for GPU-accelerated creative workloads, 3D/engineering tools, "
            f"and 1080p gaming supported by the dedicated {verified_spec.gpu_model or 'GPU'} "
            f"and {verified_spec.cpu_model} processor"
            + (
                f" paired with a {verified_spec.display_refresh_hz}Hz {verified_spec.display_panel or ''} display."
                if verified_spec.display_refresh_hz
                else "."
            )
        )
        if verified_spec.ram_gb <= 8:
            lines.append(
                "- With 8GB base RAM, light-to-moderate GPU workflows are supported out of the box, "
                "while heavier multitasking or memory-intensive tasks benefit from upgrading RAM"
                + (
                    f" (up to {verified_spec.max_ram_gb}GB)."
                    if verified_spec.ram_upgradable is True and verified_spec.max_ram_gb
                    else "."
                )
            )
        else:
            lines.append(
                f"- {verified_spec.ram_gb}GB RAM supports sustained multitasking alongside GPU-accelerated workloads."
            )
    else:
        if verified_spec.ram_gb >= 16:
            lines.append(
                f"- Well-suited for everyday business productivity, office suites, multi-tab research, "
                f"video conferencing, and software development on the {verified_spec.cpu_model} CPU with {verified_spec.ram_gb}GB RAM."
            )
        else:
            lines.append(
                f"- Best suited for everyday office productivity, web browsing, study tasks, and light coding "
                f"on the {verified_spec.cpu_model} CPU with {verified_spec.ram_gb}GB RAM."
            )
        if verified_spec.display_size_in is not None and verified_spec.display_size_in <= 14.0:
            lines.append(
                f"- Compact {verified_spec.display_size_in}\" form factor"
                + (
                    f" with {verified_spec.display_resolution} resolution"
                    if verified_spec.display_resolution
                    else ""
                )
                + " favors desk/commute portability and vertical document workspace."
            )
        if verified_spec.os_installed and "Pro" in verified_spec.os_installed:
            lines.append(
                f"- Ships with {verified_spec.os_installed}, aligning with commercial/business environments."
            )

    undocumented = _list_undocumented_fields(verified_spec)
    if undocumented:
        lines.append(
            "Undocumented in stored manufacturer record: "
            + ", ".join(undocumented)
            + ". Real-world battery runtime, thermals, and retailer pricing/stock are not claimed."
        )
    else:
        lines.append(
            "Note: Real-world battery runtime, thermal acoustics, and retailer pricing/stock are not part of manufacturer spec records."
        )

    return "\n".join(lines), metadata, source_doc_id


def build_tradeoff_notes(
    config: ProductConfiguration,
    spec: ProductSpecification | None,
    provenance_rows: list[SpecificationProvenance],
) -> tuple[str, dict[str, Any], uuid.UUID | None]:
    """Build strictly manufacturer-grounded tradeoff_notes for a verified config."""
    (
        verified_spec,
        metadata,
        source_doc_id,
        manufacturer_name,
        family_name,
        source_urls,
        source_title,
    ) = _extract_verified_guidance_context(
        config, spec, provenance_rows, doc_type="tradeoff_notes"
    )

    lines: list[str] = [
        f"Trade-Off Notes: {config.canonical_name}",
        f"Manufacturer: {manufacturer_name}",
        f"Product Family: {family_name}",
        f"Identifier ({config.identifier_type}): {config.manufacturer_sku}",
        "Verification Status: verified",
    ]
    if source_title or source_urls:
        lines.append(
            f"Official Source: {source_title or 'Manufacturer Documentation'} "
            f"({', '.join(source_urls) if source_urls else 'N/A'})"
        )

    lines.append("Technical interpretation based on verified specs:")
    if verified_spec.ram_gb <= 8:
        if verified_spec.ram_upgradable is False:
            lines.append(
                f"- Memory ceiling: {verified_spec.ram_gb}GB {verified_spec.ram_type or ''} is not upgradable "
                f"(max {verified_spec.max_ram_gb or verified_spec.ram_gb}GB), limiting future expansion for heavy multitasking."
            )
        elif verified_spec.ram_upgradable is True:
            lines.append(
                f"- Base memory: {verified_spec.ram_gb}GB {verified_spec.ram_type or ''} is modest for heavy workloads "
                f"out of the box, though upgradable up to {verified_spec.max_ram_gb}GB."
            )
        else:
            lines.append(
                f"- Base memory: {verified_spec.ram_gb}GB {verified_spec.ram_type or ''} is modest for heavy multitasking; "
                "RAM upgradeability and maximum capacity are not documented in the verified record."
            )
    else:
        if verified_spec.ram_upgradable is True and verified_spec.max_ram_gb:
            lines.append(
                f"- Memory headroom: {verified_spec.ram_gb}GB installed with documented upgrade path up to {verified_spec.max_ram_gb}GB."
            )
        elif verified_spec.ram_upgradable is None:
            lines.append(
                f"- Memory upgradeability: {verified_spec.ram_gb}GB installed; whether RAM can be upgraded further is not documented in the verified record."
            )

    if verified_spec.gpu_type == "dedicated":
        if verified_spec.weight_kg is not None and verified_spec.weight_kg >= 2.0:
            lines.append(
                f"- Portability vs performance: {verified_spec.weight_kg} kg chassis weight and 15.6\" footprint trade light-travel portability for dedicated {verified_spec.gpu_model or 'GPU'} performance."
            )
        else:
            lines.append(
                f"- Dedicated {verified_spec.gpu_model or 'GPU'} prioritizes graphics/compute capability; chassis weight and battery capacity are not documented in the verified record."
            )
    else:
        lines.append(
            "- Graphics limitation: relies on "
            + (
                verified_spec.gpu_model
                if verified_spec.gpu_model
                else "integrated/non-dedicated graphics (exact GPU model not documented)"
            )
            + ", which is not intended for demanding 3D rendering or modern AAA gaming."
        )
        if verified_spec.display_refresh_hz == 60:
            lines.append(
                "- Display refresh rate is 60Hz, prioritizing standard office/productivity use rather than high-refresh gaming."
            )

    if verified_spec.display_size_in is not None and verified_spec.display_size_in <= 14.0:
        lines.append(
            f"- Screen size: {verified_spec.display_size_in}\" panel favors portability over a larger 15.6\" workspace."
        )

    undocumented = _list_undocumented_fields(verified_spec)
    if undocumented:
        lines.append(
            "Undocumented specification fields in verified record: "
            + ", ".join(undocumented)
            + "."
        )

    return "\n".join(lines), metadata, source_doc_id


async def ingest_verified_catalogue_guidance(
    session: AsyncSession,
    embedding_provider: EmbeddingProvider,
) -> IngestionReport:
    """Idempotently ingest use_case_notes and tradeoff_notes for verified configs only."""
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
        if effective.effective_status != "verified" or config.specification is None:
            skipped += 1
            continue

        prov_rows = list(config.provenance_records)
        for doc_type, builder in (
            ("use_case_notes", build_use_case_notes),
            ("tradeoff_notes", build_tradeoff_notes),
        ):
            content, metadata, source_doc_id = builder(
                config, config.specification, prov_rows
            )
            _, created = await ingest_knowledge_document(
                session,
                configuration_id=config.id,
                doc_type=doc_type,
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
