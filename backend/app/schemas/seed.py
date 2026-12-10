"""Pydantic v2 validation schemas for curated laptop catalogue seed data."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from app.services.provenance import ALL_SPECIFICATION_FIELDS


def _normalize_required_text(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Value must not be empty or whitespace.")
    return cleaned


class ManufacturerSeed(BaseModel):
    """Validated manufacturer seed entry."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=100)
    support_portal_url: HttpUrl | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _normalize_required_text(value)


class ProductFamilySeed(BaseModel):
    """Validated product family seed entry."""

    model_config = ConfigDict(extra="forbid")

    manufacturer_name: str = Field(..., min_length=1, max_length=100)
    family_name: str = Field(..., min_length=1, max_length=150)
    series: str | None = Field(default=None, max_length=100)
    model_year: int | None = Field(default=None, ge=2015, le=2035)
    category: str = Field(default="laptop", min_length=1, max_length=50)

    @field_validator("manufacturer_name", "family_name", "category")
    @classmethod
    def strip_required(cls, value: str) -> str:
        return _normalize_required_text(value)


class ProductSpecificationSeed(BaseModel):
    """Validated nullable hardware specifications for an exact configuration."""

    model_config = ConfigDict(extra="forbid")

    cpu_brand: str | None = Field(default=None, max_length=40)
    cpu_model: str | None = Field(default=None, max_length=120)
    cpu_generation: str | None = Field(default=None, max_length=40)
    gpu_type: Literal["integrated", "dedicated", "unknown"] | None = None
    gpu_model: str | None = Field(default=None, max_length=120)
    ram_gb: int | None = Field(default=None, ge=1, le=512)
    ram_type: str | None = Field(default=None, max_length=40)
    ram_upgradable: bool | None = None
    max_ram_gb: int | None = Field(default=None, ge=1, le=512)
    storage_gb: int | None = Field(default=None, ge=16, le=32768)
    storage_type: str | None = Field(default=None, max_length=40)
    storage_slots: int | None = Field(default=None, ge=1, le=8)
    display_size_in: Decimal | None = Field(default=None, gt=0, le=25)
    display_resolution: str | None = Field(default=None, max_length=40)
    display_panel: str | None = Field(default=None, max_length=40)
    display_refresh_hz: int | None = Field(default=None, ge=30, le=500)
    battery_wh: Decimal | None = Field(default=None, gt=0, le=200)
    weight_kg: Decimal | None = Field(default=None, gt=0, le=10)
    os_installed: str | None = Field(default=None, max_length=80)
    ports_json: dict[str, Any] | None = None
    additional_specs_json: dict[str, Any] | None = None


class ManufacturerSourceDocumentSeed(BaseModel):
    """Validated official manufacturer source document entry."""

    model_config = ConfigDict(extra="forbid")

    manufacturer_name: str = Field(..., min_length=1, max_length=100)
    document_title: str = Field(..., min_length=1, max_length=255)
    source_type: Literal[
        "official_psref",
        "official_quickspecs",
        "official_spec_pdf",
        "official_techspec_page",
        "official_manual_pdf",
    ]
    source_url: HttpUrl
    document_scope: Literal["exact_sku", "family_platform"]
    retrieved_at: datetime
    notes: str | None = None

    @field_validator("manufacturer_name", "document_title")
    @classmethod
    def strip_required(cls, value: str) -> str:
        return _normalize_required_text(value)


class SpecificationProvenanceSeed(BaseModel):
    """Validated field-level provenance entry linking a config to a source doc."""

    model_config = ConfigDict(extra="forbid")

    source_url: HttpUrl
    verification_status: Literal[
        "verified", "partial", "unverified", "conflicting", "deprecated"
    ]
    verified_fields: list[str] = Field(default_factory=list)
    conflicting_fields: list[str] = Field(default_factory=list)
    verified_by: str = Field(..., min_length=1, max_length=100)
    verified_at: datetime
    conflict_notes: str | None = None

    @field_validator("verified_by")
    @classmethod
    def strip_verified_by(cls, value: str) -> str:
        return _normalize_required_text(value)

    @field_validator("verified_fields", "conflicting_fields")
    @classmethod
    def validate_spec_field_names(cls, fields: list[str]) -> list[str]:
        invalid = [f for f in fields if f not in ALL_SPECIFICATION_FIELDS]
        if invalid:
            raise ValueError(
                f"Invalid ProductSpecification field name(s): {', '.join(invalid)}"
            )
        # Deduplicate while preserving order
        return list(dict.fromkeys(fields))

    @model_validator(mode="after")
    def validate_status_consistency(self) -> SpecificationProvenanceSeed:
        if self.verification_status == "conflicting" and not (
            self.conflicting_fields or self.conflict_notes
        ):
            raise ValueError(
                "Conflicting provenance requires conflicting_fields or conflict_notes."
            )
        overlap = set(self.verified_fields) & set(self.conflicting_fields)
        if overlap:
            raise ValueError(
                f"Fields cannot be both verified and conflicting in one row: {sorted(overlap)}"
            )
        return self


class ProductConfigurationSeed(BaseModel):
    """Validated exact laptop configuration with specs and provenance."""

    model_config = ConfigDict(extra="forbid")

    manufacturer_name: str = Field(..., min_length=1, max_length=100)
    family_name: str = Field(..., min_length=1, max_length=150)
    canonical_name: str = Field(..., min_length=1, max_length=255)
    manufacturer_sku: str = Field(..., min_length=1, max_length=100)
    identifier_type: Literal["mtm", "part_number", "sku"]
    region_code: str | None = Field(default=None, max_length=20)
    is_active: bool = True
    specifications: ProductSpecificationSeed
    provenance: list[SpecificationProvenanceSeed] = Field(..., min_length=1)

    @field_validator("manufacturer_name", "family_name", "canonical_name")
    @classmethod
    def strip_required(cls, value: str) -> str:
        return _normalize_required_text(value)

    @field_validator("manufacturer_sku")
    @classmethod
    def normalize_sku(cls, value: str) -> str:
        return _normalize_required_text(value).upper()

    @field_validator("identifier_type", mode="before")
    @classmethod
    def normalize_identifier_type(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("region_code")
    @classmethod
    def normalize_region_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned or None

    @model_validator(mode="after")
    def validate_verified_fields_are_populated(self) -> ProductConfigurationSeed:
        """Missing (None) specification fields must never be claimed as verified."""
        for prov in self.provenance:
            if prov.verification_status in {"verified", "partial"}:
                missing = [
                    field
                    for field in prov.verified_fields
                    if getattr(self.specifications, field) is None
                ]
                if missing:
                    raise ValueError(
                        "Cannot mark NULL/missing specification fields as verified: "
                        f"{', '.join(missing)}"
                    )
        return self


class CatalogSeedDataset(BaseModel):
    """Top-level validated curated catalogue dataset."""

    model_config = ConfigDict(extra="forbid")

    manufacturers: list[ManufacturerSeed]
    families: list[ProductFamilySeed]
    source_documents: list[ManufacturerSourceDocumentSeed]
    configurations: list[ProductConfigurationSeed]
