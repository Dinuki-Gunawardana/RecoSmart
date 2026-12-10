"""Database integration tests for Stage 3 idempotent seed loader on recosmart_test."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DEFAULT_ENV_FILE, Settings
from app.db.seed import DEFAULT_SEED_FILE, load_seed_dataset, seed_catalog
from app.db.session import create_engine_from_settings
from app.models import (
    Manufacturer,
    ManufacturerSourceDocument,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
    SpecificationProvenance,
)
from app.schemas.seed import CatalogSeedDataset


@pytest.fixture
def test_settings() -> Settings:
    if not DEFAULT_ENV_FILE.exists():
        pytest.skip("backend/.env not configured; skipping recosmart_test seed tests.")
    return Settings()  # type: ignore[call-arg]


async def _run_with_rollback_session(
    settings: Settings,
) -> AsyncIterator[AsyncSession]:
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
async def test_seed_catalog_is_idempotent_and_preserves_nulls(
    test_settings: Settings,
) -> None:
    """Running seed_catalog twice on recosmart_test must create zero duplicates."""
    dataset = load_seed_dataset(DEFAULT_SEED_FILE)
    async for session in _run_with_rollback_session(test_settings):
        first = await seed_catalog(session, dataset)
        assert first.inserted == 59
        assert first.updated == 0
        assert first.rejected == 0

        verified_count = sum(
            1 for s in first.effective_statuses.values() if s == "verified"
        )
        partial_count = sum(
            1 for s in first.effective_statuses.values() if s == "partial"
        )
        assert verified_count == 10
        assert partial_count == 2

        # Second run must be completely idempotent
        second = await seed_catalog(session, dataset)
        assert second.inserted == 0
        assert second.updated == 0
        assert second.unchanged == 59

        # Verify exact row counts in DB
        assert (await session.scalar(select(func.count()).select_from(Manufacturer))) == 5
        assert (await session.scalar(select(func.count()).select_from(ProductFamily))) == 10
        assert (
            await session.scalar(select(func.count()).select_from(ManufacturerSourceDocument))
        ) == 8
        assert (
            await session.scalar(select(func.count()).select_from(ProductConfiguration))
        ) == 12
        assert (
            await session.scalar(select(func.count()).select_from(ProductSpecification))
        ) == 12
        assert (
            await session.scalar(select(func.count()).select_from(SpecificationProvenance))
        ) == 12

        # Verify undocumented fields remain NULL
        asus_spec = (
            await session.execute(
                select(ProductSpecification)
                .join(ProductConfiguration)
                .where(ProductConfiguration.manufacturer_sku == "X1504VA-PLATFORM")
            )
        ).scalar_one()
        assert asus_spec.cpu_model is None
        assert asus_spec.ram_gb is None
        assert asus_spec.storage_gb is None


@pytest.mark.asyncio
async def test_seed_protects_verified_data_from_weaker_evidence(
    test_settings: Settings,
) -> None:
    """Weaker incoming provenance must not downgrade an existing verified config."""
    dataset = load_seed_dataset(DEFAULT_SEED_FILE)
    async for session in _run_with_rollback_session(test_settings):
        await seed_catalog(session, dataset)

        # Build a weaker partial update for an already-verified Lenovo MTM
        weaker = CatalogSeedDataset.model_validate(
            {
                "manufacturers": [dataset.manufacturers[0].model_dump()],
                "families": [dataset.families[0].model_dump()],
                "source_documents": [dataset.source_documents[0].model_dump()],
                "configurations": [
                    {
                        "manufacturer_name": "Lenovo",
                        "family_name": "IdeaPad Slim 3 15IRU8",
                        "canonical_name": "Lenovo IdeaPad Slim 3 15IRU8 (i5-1334U / 8GB / 512GB)",
                        "manufacturer_sku": "82X700EDUS",
                        "identifier_type": "mtm",
                        "region_code": "US",
                        "specifications": {"cpu_brand": "Intel"},
                        "provenance": [
                            {
                                "source_url": str(dataset.source_documents[0].source_url),
                                "verification_status": "partial",
                                "verified_fields": ["cpu_brand"],
                                "verified_by": "weaker_attempt",
                                "verified_at": "2026-12-10T06:00:00Z",
                            }
                        ],
                    }
                ],
            }
        )
        res = await seed_catalog(session, weaker)
        assert res.effective_statuses["82X700EDUS"] == "verified"


@pytest.mark.asyncio
async def test_seed_transaction_rolls_back_on_invalid_reference(
    test_settings: Settings,
) -> None:
    """An error mid-seed must roll back the entire transaction cleanly."""
    dataset = load_seed_dataset(DEFAULT_SEED_FILE)
    # Remove source_documents while keeping a configuration referencing one
    broken = CatalogSeedDataset(
        manufacturers=dataset.manufacturers[:1],
        families=dataset.families[:1],
        source_documents=[],
        configurations=dataset.configurations[:1],
    )

    engine = create_engine_from_settings(test_settings, database_name=test_settings.POSTGRES_TEST_DB)
    try:
        with pytest.raises(ValueError, match="Referenced source_document not found"):
            async with engine.connect() as conn:
                async with conn.begin():
                    session = AsyncSession(bind=conn, expire_on_commit=False)
                    await seed_catalog(session, broken)

        async with engine.connect() as conn:
            count = await conn.scalar(select(func.count()).select_from(Manufacturer))
            assert count == 0
    finally:
        await engine.dispose()
