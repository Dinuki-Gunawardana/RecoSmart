"""Unit tests verifying ORM model registration, constraints, and nullability."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKeyConstraint

import app.models  # noqa: F401
from app.db.base import Base
from app.models import (
    PriceObservation,
    ProductKnowledgeDocument,
    ProductSpecification,
)


def test_all_eleven_tables_registered_in_metadata() -> None:
    """All 11 approved tables must be registered on Base.metadata."""
    expected_tables = {
        "manufacturers",
        "product_families",
        "product_configurations",
        "product_specifications",
        "manufacturer_source_documents",
        "specification_provenance",
        "retailer_listings",
        "price_observations",
        "sync_logs",
        "admin_audit_logs",
        "product_knowledge_documents",
        "conversations",
        "conversation_turns",
    }
    assert set(Base.metadata.tables.keys()) == expected_tables


def test_composite_foreign_keys_configured() -> None:
    """Manufacturer-consistency composite FKs must exist on configurations and provenance."""
    config_table = Base.metadata.tables["product_configurations"]
    config_fks = {
        c.name: (
            [col.name for col in c.columns],
            c.referred_table.name,
            [elem.column.name for elem in c.elements],
        )
        for c in config_table.constraints
        if isinstance(c, ForeignKeyConstraint) and len(c.columns) > 1
    }
    assert config_fks["fk_product_configurations_family_manufacturer"] == (
        ["family_id", "manufacturer_id"],
        "product_families",
        ["id", "manufacturer_id"],
    )

    prov_table = Base.metadata.tables["specification_provenance"]
    prov_fks = {
        c.name: (
            [col.name for col in c.columns],
            c.referred_table.name,
            [elem.column.name for elem in c.elements],
        )
        for c in prov_table.constraints
        if isinstance(c, ForeignKeyConstraint) and len(c.columns) > 1
    }
    assert prov_fks["fk_spec_provenance_config_manufacturer"] == (
        ["configuration_id", "manufacturer_id"],
        "product_configurations",
        ["id", "manufacturer_id"],
    )
    assert prov_fks["fk_spec_provenance_doc_manufacturer"] == (
        ["source_document_id", "manufacturer_id"],
        "manufacturer_source_documents",
        ["id", "manufacturer_id"],
    )


def test_partial_unique_and_history_indexes_present() -> None:
    """Partial unique SKU indexes and descending price-history index must be present."""
    config_indexes = {
        idx.name: idx for idx in Base.metadata.tables["product_configurations"].indexes
    }
    assert "ix_product_configs_sku_region_not_null" in config_indexes
    assert config_indexes["ix_product_configs_sku_region_not_null"].unique is True
    assert "ix_product_configs_sku_region_null" in config_indexes
    assert config_indexes["ix_product_configs_sku_region_null"].unique is True

    price_indexes = {
        idx.name: idx for idx in Base.metadata.tables["price_observations"].indexes
    }
    assert "ix_price_observations_listing_observed_at_desc" in price_indexes


def test_check_constraints_match_approved_enums() -> None:
    """Check constraints should enforce approved identifier and availability values."""
    config_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["product_configurations"].constraints
        if isinstance(c, CheckConstraint)
    }
    id_check = config_checks["ck_product_configurations_identifier_type"]
    for allowed in ("mtm", "part_number", "sku"):
        assert allowed in id_check
    assert "service_tag_ref" not in id_check

    obs_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["price_observations"].constraints
        if isinstance(c, CheckConstraint)
    }
    avail_check = obs_checks["ck_price_observations_availability_status"]
    for allowed in ("in_stock", "out_of_stock", "unknown"):
        assert allowed in avail_check


def test_product_specification_fields_are_nullable() -> None:
    """Missing technical specifications must remain nullable (never defaulted to 0)."""
    spec_table = Base.metadata.tables["product_specifications"]
    non_nullable_cols = {col.name for col in spec_table.columns if not col.nullable}
    assert non_nullable_cols == {"id", "configuration_id", "updated_at"}

    spec = ProductSpecification(configuration_id=uuid.uuid4())
    assert spec.cpu_model is None
    assert spec.ram_gb is None
    assert spec.storage_gb is None


def test_knowledge_document_has_pgvector_embedding_column() -> None:
    """ProductKnowledgeDocument must expose the 384-dim pgvector embedding column."""
    knowledge_cols = set(ProductKnowledgeDocument.__table__.columns.keys())
    assert "embedding" in knowledge_cols
    assert ProductKnowledgeDocument.__table__.columns["embedding"].type.dim == 384
    assert {"id", "configuration_id", "doc_type", "content", "metadata_json", "updated_at"} <= knowledge_cols


def test_price_observation_has_append_only_listeners() -> None:
    """PriceObservation table should register after_create DDL for immutability trigger."""
    from app.models.retailer import (
        PRICE_OBSERVATION_IMMUTABLE_FUNCTION_SQL,
        PRICE_OBSERVATION_IMMUTABLE_TRIGGER_SQL,
    )

    assert len(PriceObservation.__table__.dispatch.after_create.listeners) == 3
    assert "BEFORE UPDATE OR DELETE ON price_observations" in PRICE_OBSERVATION_IMMUTABLE_TRIGGER_SQL
    assert "RAISE EXCEPTION" in PRICE_OBSERVATION_IMMUTABLE_FUNCTION_SQL
