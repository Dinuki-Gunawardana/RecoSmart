"""Unit tests for Stage 3 seed Pydantic schemas and effective provenance calculation."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.db.seed import DEFAULT_SEED_FILE, load_seed_dataset
from app.models.catalog import ProductSpecification
from app.models.provenance import SpecificationProvenance
from app.schemas.seed import ProductConfigurationSeed, SpecificationProvenanceSeed
from app.services.provenance import compute_effective_verification_status


def test_curated_seed_dataset_validates_cleanly() -> None:
    """The curated JSON dataset must pass full Pydantic validation."""
    dataset = load_seed_dataset(DEFAULT_SEED_FILE)
    assert len(dataset.manufacturers) == 5
    assert len(dataset.families) == 10
    assert len(dataset.source_documents) == 8
    assert len(dataset.configurations) == 12


def test_sku_identifier_and_region_normalization() -> None:
    """SKUs, identifier types, and region codes must be normalized cleanly."""
    cfg = ProductConfigurationSeed(
        manufacturer_name="  Acer ",
        family_name=" Aspire 5 ",
        canonical_name=" Acer Aspire 5 ",
        manufacturer_sku="  nx.khjaa.001 ",
        identifier_type=" PART_NUMBER ",
        region_code="  lk ",
        specifications={"cpu_brand": "Intel"},
        provenance=[
            {
                "source_url": "https://www.acer.com/us-en/support",
                "verification_status": "partial",
                "verified_fields": ["cpu_brand"],
                "verified_by": "curator",
                "verified_at": datetime.now(timezone.utc),
            }
        ],
    )
    assert cfg.manufacturer_sku == "NX.KHJAA.001"
    assert cfg.identifier_type == "part_number"
    assert cfg.region_code == "LK"

    cfg_blank_region = ProductConfigurationSeed(
        manufacturer_name="Acer",
        family_name="Aspire 5",
        canonical_name="Acer Aspire 5",
        manufacturer_sku="nx.khjaa.002",
        identifier_type="sku",
        region_code="   ",
        specifications={"cpu_brand": "Intel"},
        provenance=[
            {
                "source_url": "https://www.acer.com/us-en/support",
                "verification_status": "partial",
                "verified_fields": ["cpu_brand"],
                "verified_by": "curator",
                "verified_at": datetime.now(timezone.utc),
            }
        ],
    )
    assert cfg_blank_region.region_code is None


def test_invalid_identifier_and_spec_field_names_rejected() -> None:
    """Unsupported identifier types and unknown spec field names must fail validation."""
    with pytest.raises(ValidationError):
        SpecificationProvenanceSeed(
            source_url="https://psref.lenovo.com/",
            verification_status="verified",
            verified_fields=["nonexistent_ram_field"],
            verified_by="curator",
            verified_at=datetime.now(timezone.utc),
        )

    with pytest.raises(ValidationError):
        ProductConfigurationSeed(
            manufacturer_name="Dell",
            family_name="Latitude 5440",
            canonical_name="Dell Latitude",
            manufacturer_sku="TAG123",
            identifier_type="service_tag_ref",
            specifications={"cpu_brand": "Intel"},
            provenance=[
                {
                    "source_url": "https://www.dell.com/support/manuals",
                    "verification_status": "partial",
                    "verified_fields": ["cpu_brand"],
                    "verified_by": "curator",
                    "verified_at": datetime.now(timezone.utc),
                }
            ],
        )


def test_missing_spec_cannot_be_marked_verified() -> None:
    """NULL/missing specification fields must not be claimed as verified."""
    with pytest.raises(ValidationError, match="Cannot mark NULL/missing"):
        ProductConfigurationSeed(
            manufacturer_name="Lenovo",
            family_name="IdeaPad",
            canonical_name="Test",
            manufacturer_sku="82X700TEST",
            identifier_type="mtm",
            specifications={"cpu_brand": "Intel", "ram_gb": None},
            provenance=[
                {
                    "source_url": "https://psref.lenovo.com/",
                    "verification_status": "verified",
                    "verified_fields": ["cpu_brand", "ram_gb"],
                    "verified_by": "curator",
                    "verified_at": datetime.now(timezone.utc),
                }
            ],
        )


def _make_prov(
    status: str,
    *,
    verified_fields: list[str] | None = None,
    conflicting_fields: list[str] | None = None,
) -> SpecificationProvenance:
    return SpecificationProvenance(
        manufacturer_id=uuid.uuid4(),
        configuration_id=uuid.uuid4(),
        source_document_id=uuid.uuid4(),
        verification_status=status,
        verified_fields_json=verified_fields or [],
        conflicting_fields_json=conflicting_fields or [],
        verified_by="curator",
        verified_at=datetime.now(timezone.utc),
    )


def test_effective_status_verified_partial_conflicting_unverified_and_deprecated() -> None:
    """Effective verification status must follow all architecture rules."""
    full_spec = ProductSpecification(
        configuration_id=uuid.uuid4(),
        cpu_brand="Intel",
        cpu_model="Core i5-1334U",
        ram_gb=8,
        storage_gb=512,
        display_size_in=Decimal("15.60"),
        display_resolution="1920x1080",
    )

    # 1. Verified: all 6 core fields + all populated fields covered, no conflicts
    res_verified = compute_effective_verification_status(
        full_spec,
        [
            _make_prov(
                "verified",
                verified_fields=[
                    "cpu_brand",
                    "cpu_model",
                    "ram_gb",
                    "storage_gb",
                    "display_size_in",
                    "display_resolution",
                ],
            )
        ],
    )
    assert res_verified.effective_status == "verified"
    assert res_verified.eligible_for_discovery is True

    # 2. Partial: missing core field evidence
    res_partial = compute_effective_verification_status(
        full_spec,
        [_make_prov("verified", verified_fields=["cpu_brand", "ram_gb"])],
    )
    assert res_partial.effective_status == "partial"
    assert res_partial.eligible_for_discovery is True
    assert "cpu_model" in res_partial.missing_core_fields
    assert "storage_gb" in res_partial.unverified_populated_fields

    # 3. Field-level conflict: suppresses only cpu_model, keeps ram_gb & storage_gb
    res_field_conflict = compute_effective_verification_status(
        full_spec,
        [
            _make_prov("verified", verified_fields=["cpu_model", "ram_gb", "storage_gb"]),
            _make_prov("conflicting", conflicting_fields=["cpu_model"]),
        ],
    )
    assert res_field_conflict.effective_status == "partial"
    assert res_field_conflict.has_unresolved_conflicts is True
    assert res_field_conflict.conflicting_fields == frozenset({"cpu_model"})
    assert res_field_conflict.verified_fields == frozenset({"ram_gb", "storage_gb"})

    # 4. Fully conflicting: no uncontested verified fields remain
    res_conflicting = compute_effective_verification_status(
        full_spec,
        [
            _make_prov("partial", verified_fields=["cpu_model"]),
            _make_prov("conflicting", conflicting_fields=["cpu_model"]),
        ],
    )
    assert res_conflicting.effective_status == "conflicting"
    assert res_conflicting.eligible_for_discovery is False

    # 5. Deprecated rows ignored -> unverified
    res_deprecated = compute_effective_verification_status(
        full_spec,
        [_make_prov("deprecated", verified_fields=["cpu_brand", "ram_gb"])],
    )
    assert res_deprecated.effective_status == "unverified"
    assert res_deprecated.eligible_for_discovery is False
