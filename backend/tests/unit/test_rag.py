"""Unit tests for RAG embeddings, provenance-safe summary building, and validation."""

from __future__ import annotations

import uuid
from datetime import date

import pytest

from app.models.catalog import (
    Manufacturer,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
)
from app.models.provenance import ManufacturerSourceDocument, SpecificationProvenance
from app.rag.embeddings import (
    EMBEDDING_DIMENSION,
    EmbeddingError,
    SentenceTransformerEmbeddingProvider,
    _validate_vector,
)
from app.rag.ingestion import IngestionError, build_verified_spec_summary


def _make_sample_config(
    *,
    verified_fields: list[str],
    status: str = "verified",
    conflicting_fields: list[str] | None = None,
) -> tuple[ProductConfiguration, ProductSpecification, list[SpecificationProvenance]]:
    mfg = Manufacturer(id=uuid.uuid4(), name="Lenovo")
    family = ProductFamily(id=uuid.uuid4(), manufacturer_id=mfg.id, family_name="ThinkPad L14")
    config = ProductConfiguration(
        id=uuid.uuid4(),
        manufacturer_id=mfg.id,
        family_id=family.id,
        canonical_name="Lenovo ThinkPad L14 Gen 4",
        manufacturer_sku="21H10000US",
        identifier_type="mtm",
    )
    config.manufacturer = mfg
    config.family = family

    spec = ProductSpecification(
        configuration_id=config.id,
        cpu_brand="Intel",
        cpu_model="Core i5-1335U",
        ram_gb=16,
        storage_gb=512,
        display_size_in=14.0,
        display_resolution="1920x1080",
        weight_kg=1.4,
    )
    src = ManufacturerSourceDocument(
        id=uuid.uuid4(),
        manufacturer_id=mfg.id,
        document_title="ThinkPad L14 Gen 4 PSREF",
        source_type="official_psref",
        document_scope="exact_sku",
        source_url="https://psref.lenovo.com/Detail/ThinkPad_L14_Gen_4?M=21H10000US",
    )
    prov = SpecificationProvenance(
        configuration_id=config.id,
        manufacturer_id=mfg.id,
        source_document_id=src.id,
        verification_status=status,
        verified_fields_json=verified_fields,
        conflicting_fields_json=conflicting_fields or [],
        verified_at=date(2026, 12, 11),
    )
    prov.source_document = src
    return config, spec, [prov]


def test_validate_vector_enforces_384_dimensions() -> None:
    vec = _validate_vector([0.1] * EMBEDDING_DIMENSION)
    assert len(vec) == 384
    with pytest.raises(EmbeddingError, match="384"):
        _validate_vector([0.1] * 128)


def test_embedding_provider_rejects_empty_text() -> None:
    provider = SentenceTransformerEmbeddingProvider()
    with pytest.raises(EmbeddingError, match="empty"):
        provider.embed_query("   ")
    with pytest.raises(EmbeddingError, match="empty"):
        provider.embed_documents(["valid", "   "])


def test_build_summary_restricts_partial_to_verified_fields() -> None:
    config, spec, prov = _make_sample_config(
        verified_fields=["cpu_brand", "ram_gb"],
        status="partial",
    )
    content, metadata, source_id, effective = build_verified_spec_summary(
        config, spec, prov
    )
    assert effective.effective_status == "partial"
    assert source_id == prov[0].source_document_id
    assert "CPU Brand: Intel" in content
    assert "RAM (GB): 16" in content
    # Unverified populated fields must NOT enter RAG content
    assert "Core i5-1335U" not in content
    assert "1.4" not in content
    assert metadata["verification_status"] == "partial"
    assert metadata["verified_fields"] == ["cpu_brand", "ram_gb"]


def test_build_summary_rejects_unverified_or_conflicting() -> None:
    config, spec, prov = _make_sample_config(
        verified_fields=[],
        status="conflicting",
        conflicting_fields=["cpu_model"],
    )
    with pytest.raises(IngestionError, match="conflicting"):
        build_verified_spec_summary(config, spec, prov)
