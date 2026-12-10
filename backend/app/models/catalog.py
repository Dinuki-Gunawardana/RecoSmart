"""Catalog ORM models: manufacturers, product families, configurations, and specs."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.knowledge import ProductKnowledgeDocument
    from app.models.provenance import ManufacturerSourceDocument, SpecificationProvenance
    from app.models.retailer import RetailerListing


class Manufacturer(Base):
    """Laptop hardware manufacturer (e.g., ASUS, Lenovo, HP, Dell, Acer)."""

    __tablename__ = "manufacturers"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    support_portal_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    families: Mapped[list[ProductFamily]] = relationship(back_populates="manufacturer")
    configurations: Mapped[list[ProductConfiguration]] = relationship(
        back_populates="manufacturer"
    )
    source_documents: Mapped[list[ManufacturerSourceDocument]] = relationship(
        back_populates="manufacturer"
    )


class ProductFamily(Base):
    """Laptop model series or chassis platform (not an exact retail SKU)."""

    __tablename__ = "product_families"
    __table_args__ = (
        UniqueConstraint(
            "manufacturer_id",
            "family_name",
            name="uq_product_families_manufacturer_name",
        ),
        UniqueConstraint(
            "id",
            "manufacturer_id",
            name="uq_product_families_id_manufacturer",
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
    family_name: Mapped[str] = mapped_column(String(150), nullable=False)
    series: Mapped[str | None] = mapped_column(String(100), nullable=True)
    model_year: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    category: Mapped[str] = mapped_column(
        String(50), nullable=False, default="laptop", server_default=text("'laptop'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    manufacturer: Mapped[Manufacturer] = relationship(back_populates="families")
    configurations: Mapped[list[ProductConfiguration]] = relationship(
        back_populates="family",
        overlaps="configurations,manufacturer",
    )


class ProductConfiguration(Base):
    """Exact hardware configuration identified by a manufacturer SKU/MTM/part number."""

    __tablename__ = "product_configurations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["family_id", "manufacturer_id"],
            ["product_families.id", "product_families.manufacturer_id"],
            ondelete="RESTRICT",
            name="fk_product_configurations_family_manufacturer",
        ),
        CheckConstraint(
            "identifier_type IN ('mtm', 'part_number', 'sku')",
            name="ck_product_configurations_identifier_type",
        ),
        UniqueConstraint(
            "id",
            "manufacturer_id",
            name="uq_product_configurations_id_manufacturer",
        ),
        Index(
            "ix_product_configs_sku_region_not_null",
            "manufacturer_id",
            "identifier_type",
            "manufacturer_sku",
            "region_code",
            unique=True,
            postgresql_where=text("region_code IS NOT NULL"),
        ),
        Index(
            "ix_product_configs_sku_region_null",
            "manufacturer_id",
            "identifier_type",
            "manufacturer_sku",
            unique=True,
            postgresql_where=text("region_code IS NULL"),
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
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(255), nullable=False)
    manufacturer_sku: Mapped[str] = mapped_column(String(100), nullable=False)
    identifier_type: Mapped[str] = mapped_column(String(40), nullable=False)
    region_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    manufacturer: Mapped[Manufacturer] = relationship(
        back_populates="configurations",
        overlaps="family",
    )
    family: Mapped[ProductFamily] = relationship(
        back_populates="configurations",
        overlaps="configurations,manufacturer",
    )
    specification: Mapped[ProductSpecification | None] = relationship(
        back_populates="configuration", uselist=False
    )
    provenance_records: Mapped[list[SpecificationProvenance]] = relationship(
        back_populates="configuration",
        overlaps="manufacturer",
    )
    retailer_listings: Mapped[list[RetailerListing]] = relationship(
        back_populates="configuration"
    )
    knowledge_documents: Mapped[list[ProductKnowledgeDocument]] = relationship(
        back_populates="configuration"
    )


class ProductSpecification(Base):
    """Structured technical specifications (nullable when undocumented)."""

    __tablename__ = "product_specifications"
    __table_args__ = (
        CheckConstraint(
            "gpu_type IS NULL OR gpu_type IN ('integrated', 'dedicated', 'unknown')",
            name="ck_product_specifications_gpu_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    configuration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_configurations.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    cpu_brand: Mapped[str | None] = mapped_column(String(40), nullable=True)
    cpu_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cpu_generation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    gpu_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    gpu_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    ram_gb: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    ram_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ram_upgradable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    max_ram_gb: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    storage_gb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    storage_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    storage_slots: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    display_size_in: Mapped[Decimal | None] = mapped_column(Numeric(4, 2), nullable=True)
    display_resolution: Mapped[str | None] = mapped_column(String(40), nullable=True)
    display_panel: Mapped[str | None] = mapped_column(String(40), nullable=True)
    display_refresh_hz: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    battery_wh: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(4, 2), nullable=True)
    os_installed: Mapped[str | None] = mapped_column(String(80), nullable=True)
    ports_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    additional_specs_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    configuration: Mapped[ProductConfiguration] = relationship(
        back_populates="specification"
    )
