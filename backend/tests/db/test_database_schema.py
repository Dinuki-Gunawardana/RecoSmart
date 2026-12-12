"""PostgreSQL integration tests for Stage 2 schema, constraints, triggers, and migrations."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import delete, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DEFAULT_ENV_FILE, Settings
from app.db.session import create_engine_from_settings, create_session_factory
from app.models import (
    Manufacturer,
    ManufacturerSourceDocument,
    PriceObservation,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
    RetailerListing,
    SpecificationProvenance,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _get_test_settings() -> Settings:
    if not DEFAULT_ENV_FILE.exists():
        pytest.skip("backend/.env not configured; skipping PostgreSQL DB tests.")
    return Settings()  # type: ignore[call-arg]


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Provide an isolated transactional AsyncSession on recosmart_test that rolls back."""
    settings = _get_test_settings()
    engine = create_engine_from_settings(settings, database_name=settings.POSTGRES_TEST_DB)
    try:
        async with engine.connect() as conn:
            trans = await conn.begin()
            session = AsyncSession(bind=conn, expire_on_commit=False)
            try:
                yield session
            finally:
                await session.close()
                await trans.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_schema_tables_indexes_and_trigger_exist(db_session: AsyncSession) -> None:
    """All 11 tables, custom indexes, and append-only trigger must exist in recosmart_test."""
    tables = set(
        (
            await db_session.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' AND tablename != 'alembic_version'"
                )
            )
        )
        .scalars()
        .all()
    )
    assert tables == {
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

    indexes = set(
        (
            await db_session.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = 'public' AND indexname LIKE 'ix_%'"
                )
            )
        )
        .scalars()
        .all()
    )
    assert {
        "ix_product_configs_sku_region_not_null",
        "ix_product_configs_sku_region_null",
        "ix_price_observations_listing_observed_at_desc",
    } <= indexes

    trigger_exists = (
        await db_session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_trigger "
                "WHERE tgname = 'trg_price_observations_immutable')"
            )
        )
    ).scalar()
    func_exists = (
        await db_session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_proc "
                "WHERE proname = 'prevent_price_observations_mutation')"
            )
        )
    ).scalar()
    pgvector_enabled = (
        await db_session.execute(
            text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
        )
    ).scalar()

    assert trigger_exists is True
    assert func_exists is True
    assert pgvector_enabled is True


@pytest.mark.asyncio
async def test_pgvector_384_cosine_similarity(db_session: AsyncSession) -> None:
    """PostgreSQL pgvector extension must support VECTOR(384) and cosine similarity."""
    ext_version = (
        await db_session.execute(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        )
    ).scalar_one()
    assert ext_version is not None

    await db_session.execute(
        text("CREATE TEMP TABLE tmp_vec_test (id int, emb vector(384)) ON COMMIT DROP")
    )
    vec_a = "[" + ",".join("1.0" if i == 0 else "0.0" for i in range(384)) + "]"
    vec_b = "[" + ",".join("1.0" if i == 1 else "0.0" for i in range(384)) + "]"
    await db_session.execute(
        text(
            "INSERT INTO tmp_vec_test (id, emb) VALUES "
            "(1, CAST(:vec_a AS vector)), (2, CAST(:vec_b AS vector))"
        ),
        {"vec_a": vec_a, "vec_b": vec_b},
    )

    rows = (
        (
            await db_session.execute(
                text(
                    "SELECT id, vector_dims(emb) AS dims, "
                    "(1 - (emb <=> CAST(:q AS vector))) AS cosine_sim "
                    "FROM tmp_vec_test ORDER BY emb <=> CAST(:q AS vector) ASC"
                ),
                {"q": vec_a},
            )
        )
        .mappings()
        .all()
    )
    assert len(rows) == 2
    assert rows[0]["id"] == 1
    assert rows[0]["dims"] == 384
    assert rows[0]["cosine_sim"] == pytest.approx(1.0)
    assert rows[1]["id"] == 2
    assert rows[1]["cosine_sim"] == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_composite_fk_enforces_manufacturer_consistency(
    db_session: AsyncSession,
) -> None:
    """Configurations and provenance must reject cross-manufacturer references."""
    m1 = Manufacturer(name=f"ASUS-{uuid.uuid4()}")
    m2 = Manufacturer(name=f"Lenovo-{uuid.uuid4()}")
    db_session.add_all([m1, m2])
    await db_session.flush()

    f1 = ProductFamily(manufacturer_id=m1.id, family_name="Vivobook 15")
    db_session.add(f1)
    await db_session.flush()

    # Cross-manufacturer family reference must fail
    bad_config = ProductConfiguration(
        manufacturer_id=m2.id,
        family_id=f1.id,
        canonical_name="Mismatched Config",
        manufacturer_sku="90NB0001",
        identifier_type="part_number",
    )
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(bad_config)
            await db_session.flush()

    # Valid config + doc for m1, doc for m2
    good_config = ProductConfiguration(
        manufacturer_id=m1.id,
        family_id=f1.id,
        canonical_name="ASUS Vivobook 15",
        manufacturer_sku="90NB0001",
        identifier_type="part_number",
    )
    doc_m2 = ManufacturerSourceDocument(
        manufacturer_id=m2.id,
        document_title="Lenovo PSREF",
        source_type="official_psref",
        source_url="https://psref.lenovo.com/example",
        document_scope="exact_sku",
        retrieved_at=datetime.now(timezone.utc),
    )
    db_session.add_all([good_config, doc_m2])
    await db_session.flush()

    # Provenance linking m1 config to m2 document must fail
    bad_prov = SpecificationProvenance(
        manufacturer_id=m1.id,
        configuration_id=good_config.id,
        source_document_id=doc_m2.id,
        verification_status="verified",
        verified_fields_json=["cpu_model"],
        verified_by="curator",
        verified_at=datetime.now(timezone.utc),
    )
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(bad_prov)
            await db_session.flush()


@pytest.mark.asyncio
async def test_partial_unique_indexes_and_identifier_checks(
    db_session: AsyncSession,
) -> None:
    """Partial unique indexes must enforce SKU uniqueness with and without region_code."""
    m1 = Manufacturer(name=f"Acer-{uuid.uuid4()}")
    m2 = Manufacturer(name=f"HP-{uuid.uuid4()}")
    db_session.add_all([m1, m2])
    await db_session.flush()

    f1 = ProductFamily(manufacturer_id=m1.id, family_name="Aspire 5")
    f2 = ProductFamily(manufacturer_id=m2.id, family_name="ProBook 450")
    db_session.add_all([f1, f2])
    await db_session.flush()

    # Reject unsupported identifier_type
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(
                ProductConfiguration(
                    manufacturer_id=m1.id,
                    family_id=f1.id,
                    canonical_name="Invalid Identifier",
                    manufacturer_sku="ABC123",
                    identifier_type="service_tag_ref",
                )
            )
            await db_session.flush()

    # Global (NULL region_code) uniqueness
    db_session.add(
        ProductConfiguration(
            manufacturer_id=m1.id,
            family_id=f1.id,
            canonical_name="Aspire Global",
            manufacturer_sku="NX.TEST.001",
            identifier_type="part_number",
            region_code=None,
        )
    )
    await db_session.flush()

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(
                ProductConfiguration(
                    manufacturer_id=m1.id,
                    family_id=f1.id,
                    canonical_name="Aspire Global Dup",
                    manufacturer_sku="NX.TEST.001",
                    identifier_type="part_number",
                    region_code=None,
                )
            )
            await db_session.flush()

    # Regional uniqueness + same SKU allowed for different manufacturer
    db_session.add_all(
        [
            ProductConfiguration(
                manufacturer_id=m1.id,
                family_id=f1.id,
                canonical_name="Aspire LK",
                manufacturer_sku="NX.TEST.001",
                identifier_type="part_number",
                region_code="LK",
            ),
            ProductConfiguration(
                manufacturer_id=m2.id,
                family_id=f2.id,
                canonical_name="HP Same SKU",
                manufacturer_sku="NX.TEST.001",
                identifier_type="part_number",
                region_code=None,
            ),
        ]
    )
    await db_session.flush()

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(
                ProductConfiguration(
                    manufacturer_id=m1.id,
                    family_id=f1.id,
                    canonical_name="Aspire LK Dup",
                    manufacturer_sku="NX.TEST.001",
                    identifier_type="part_number",
                    region_code="LK",
                )
            )
            await db_session.flush()


@pytest.mark.asyncio
async def test_nullable_specs_provenance_and_retailer_append_only(
    db_session: AsyncSession,
) -> None:
    """Verify nullable specs, provenance checks, availability enum, and append-only trigger."""
    m = Manufacturer(name=f"Dell-{uuid.uuid4()}")
    db_session.add(m)
    await db_session.flush()

    fam = ProductFamily(manufacturer_id=m.id, family_name="Inspiron 15")
    doc = ManufacturerSourceDocument(
        manufacturer_id=m.id,
        document_title="Dell Setup and Specs",
        source_type="official_spec_pdf",
        source_url="https://www.dell.com/support/manuals/example",
        document_scope="family_platform",
        retrieved_at=datetime.now(timezone.utc),
    )
    db_session.add_all([fam, doc])
    await db_session.flush()

    cfg = ProductConfiguration(
        manufacturer_id=m.id,
        family_id=fam.id,
        canonical_name="Dell Inspiron 15 3530",
        manufacturer_sku="DELL-3530-LK",
        identifier_type="sku",
        region_code="LK",
    )
    db_session.add(cfg)
    await db_session.flush()

    spec = ProductSpecification(configuration_id=cfg.id, cpu_brand="Intel", ram_gb=8)
    db_session.add(spec)
    await db_session.flush()
    assert spec.storage_gb is None

    # Invalid provenance status rejected
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(
                SpecificationProvenance(
                    manufacturer_id=m.id,
                    configuration_id=cfg.id,
                    source_document_id=doc.id,
                    verification_status="guessed",
                    verified_fields_json=["cpu_brand"],
                    verified_by="curator",
                    verified_at=datetime.now(timezone.utc),
                )
            )
            await db_session.flush()

    listing = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-{uuid.uuid4()}",
        configuration_id=cfg.id,
        match_status="matched_verified",
        listing_title="Dell Inspiron 15",
        product_url="https://www.kapruka.com/example",
        last_seen_at=datetime.now(timezone.utc),
    )
    db_session.add(listing)
    await db_session.flush()

    # Invalid availability_status rejected
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(
                PriceObservation(
                    listing_id=listing.id,
                    price_amount=Decimal("195000.00"),
                    currency="LKR",
                    availability_status="maybe",
                    observed_at=datetime.now(timezone.utc),
                )
            )
            await db_session.flush()

    # Valid observations including 'unknown'
    obs = PriceObservation(
        listing_id=listing.id,
        price_amount=Decimal("195000.00"),
        currency="LKR",
        availability_status="unknown",
        observed_at=datetime.now(timezone.utc),
    )
    db_session.add(obs)
    await db_session.flush()

    # Append-only trigger must reject UPDATE and DELETE
    with pytest.raises(DBAPIError, match="append-only"):
        async with db_session.begin_nested():
            await db_session.execute(
                update(PriceObservation)
                .where(PriceObservation.id == obs.id)
                .values(price_amount=Decimal("100.00"))
            )

    with pytest.raises(DBAPIError, match="append-only"):
        async with db_session.begin_nested():
            await db_session.execute(
                delete(PriceObservation).where(PriceObservation.id == obs.id)
            )


def test_alembic_downgrade_and_reupgrade_on_test_db_only() -> None:
    """Verify migration reversibility against recosmart_test only (never recosmart)."""
    settings = _get_test_settings()
    alembic_exe = str(Path(sys.executable).with_name("alembic.exe"))
    env = os.environ.copy()
    env["POSTGRES_DB"] = settings.POSTGRES_TEST_DB

    down = subprocess.run(
        [alembic_exe, "downgrade", "base"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert down.returncode == 0, down.stderr

    up = subprocess.run(
        [alembic_exe, "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert up.returncode == 0, up.stderr
