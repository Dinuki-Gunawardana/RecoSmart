"""Database integration tests for Stage 3 idempotent seed loader on recosmart_test."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone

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
from app.services.provenance import compute_effective_verification_status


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
        assert first.inserted == 49
        assert first.updated == 0
        assert first.rejected == 0

        verified_count = sum(
            1 for s in first.effective_statuses.values() if s == "verified"
        )
        partial_count = sum(
            1 for s in first.effective_statuses.values() if s == "partial"
        )
        assert verified_count == 8
        assert partial_count == 2

        # Second run must be completely idempotent
        second = await seed_catalog(session, dataset)
        assert second.inserted == 0
        assert second.updated == 0
        assert second.unchanged == 49

        # Verify exact row counts in DB
        assert (await session.scalar(select(func.count()).select_from(Manufacturer))) == 3
        assert (await session.scalar(select(func.count()).select_from(ProductFamily))) == 8
        assert (
            await session.scalar(select(func.count()).select_from(ManufacturerSourceDocument))
        ) == 8
        assert (
            await session.scalar(select(func.count()).select_from(ProductConfiguration))
        ) == 10
        assert (
            await session.scalar(select(func.count()).select_from(ProductSpecification))
        ) == 10
        assert (
            await session.scalar(select(func.count()).select_from(SpecificationProvenance))
        ) == 10

        # Verify undocumented fields remain NULL on partial configurations
        lenovo_partial_spec = (
            await session.execute(
                select(ProductSpecification)
                .join(ProductConfiguration)
                .where(ProductConfiguration.manufacturer_sku == "21JK0084US")
            )
        ).scalar_one()
        assert lenovo_partial_spec.cpu_model is None
        assert lenovo_partial_spec.ram_gb is None

        hp_partial_spec = (
            await session.execute(
                select(ProductSpecification)
                .join(ProductConfiguration)
                .where(ProductConfiguration.manufacturer_sku == "818X1EA")
            )
        ).scalar_one()
        assert hp_partial_spec.cpu_model is None
        assert hp_partial_spec.ram_gb is None


@pytest.mark.asyncio
async def test_seed_protects_verified_data_from_weaker_evidence(
    test_settings: Settings,
) -> None:
    """Weaker incoming provenance must not downgrade an existing verified config."""
    dataset = load_seed_dataset(DEFAULT_SEED_FILE)
    async for session in _run_with_rollback_session(test_settings):
        await seed_catalog(session, dataset)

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
async def test_seed_upgrades_partial_to_verified_when_stronger_evidence_arrives(
    test_settings: Settings,
) -> None:
    """A partial configuration must upgrade cleanly to verified with full evidence."""
    dataset = load_seed_dataset(DEFAULT_SEED_FILE)
    async for session in _run_with_rollback_session(test_settings):
        await seed_catalog(session, dataset)

        stronger = CatalogSeedDataset.model_validate(
            {
                "manufacturers": [dataset.manufacturers[0].model_dump()],
                "families": [dataset.families[1].model_dump()],
                "source_documents": [dataset.source_documents[1].model_dump()],
                "configurations": [
                    {
                        "manufacturer_name": "Lenovo",
                        "family_name": "ThinkPad E14 Gen 5 (Intel)",
                        "canonical_name": "Lenovo ThinkPad E14 Gen 5 (i5-1335U / 16GB / 256GB)",
                        "manufacturer_sku": "21JK0084US",
                        "identifier_type": "mtm",
                        "region_code": "US",
                        "specifications": {
                            "cpu_brand": "Intel",
                            "cpu_model": "Core i5-1335U",
                            "ram_gb": 16,
                            "storage_gb": 256,
                            "display_size_in": "14.00",
                            "display_resolution": "1920x1200",
                            "display_panel": "IPS",
                            "display_refresh_hz": 60,
                            "battery_wh": "57.00",
                            "ports_json": {
                                "usb_2_0": 1,
                                "usb_a_3_2_gen1": 1,
                                "usb_c_3_2_gen2": 1,
                                "thunderbolt_4": 1,
                                "hdmi_2_1": 1,
                                "rj45_ethernet": 1,
                                "audio_combo_jack": 1,
                            },
                        },
                        "provenance": [
                            {
                                "source_url": str(dataset.source_documents[1].source_url),
                                "verification_status": "verified",
                                "verified_fields": [
                                    "cpu_brand",
                                    "cpu_model",
                                    "ram_gb",
                                    "storage_gb",
                                    "display_size_in",
                                    "display_resolution",
                                    "display_panel",
                                    "display_refresh_hz",
                                    "battery_wh",
                                    "ports_json",
                                ],
                                "verified_by": "curator_upgrade",
                                "verified_at": "2026-12-10T07:00:00Z",
                            }
                        ],
                    }
                ],
            }
        )
        res = await seed_catalog(session, stronger)
        assert res.effective_statuses["21JK0084US"] == "verified"


@pytest.mark.asyncio
async def test_seed_preserves_deprecated_provenance_when_adding_new_active_row(
    test_settings: Settings,
) -> None:
    """Deprecated provenance rows must remain preserved when active rows are seeded."""
    dataset = load_seed_dataset(DEFAULT_SEED_FILE)
    async for session in _run_with_rollback_session(test_settings):
        await seed_catalog(session, dataset)

        cfg = (
            await session.execute(
                select(ProductConfiguration).where(
                    ProductConfiguration.manufacturer_sku == "82X700EDUS"
                )
            )
        ).scalar_one()
        prov = (
            await session.execute(
                select(SpecificationProvenance).where(
                    SpecificationProvenance.configuration_id == cfg.id
                )
            )
        ).scalar_one()
        prov.verification_status = "deprecated"
        await session.flush()

        single_doc_dataset = CatalogSeedDataset.model_validate(
            {
                "manufacturers": [dataset.manufacturers[0].model_dump()],
                "families": [dataset.families[0].model_dump()],
                "source_documents": [dataset.source_documents[0].model_dump()],
                "configurations": [dataset.configurations[0].model_dump()],
            }
        )
        res = await seed_catalog(session, single_doc_dataset)
        assert res.effective_statuses["82X700EDUS"] == "verified"

        all_rows = (
            await session.execute(
                select(SpecificationProvenance).where(
                    SpecificationProvenance.configuration_id == cfg.id
                )
            )
        ).scalars().all()
        assert len(all_rows) == 2
        statuses = {r.verification_status for r in all_rows}
        assert statuses == {"deprecated", "verified"}


@pytest.mark.asyncio
async def test_seed_records_conflict_and_suppresses_disputed_fields_only(
    test_settings: Settings,
) -> None:
    """A genuine conflict update must persist and suppress only the disputed field."""
    dataset = load_seed_dataset(DEFAULT_SEED_FILE)
    async for session in _run_with_rollback_session(test_settings):
        await seed_catalog(session, dataset)

        conflict_update = CatalogSeedDataset.model_validate(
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
                        "specifications": dataset.configurations[0].specifications.model_dump(),
                        "provenance": [
                            {
                                "source_url": str(dataset.source_documents[0].source_url),
                                "verification_status": "conflicting",
                                "verified_fields": [],
                                "conflicting_fields": ["cpu_model"],
                                "verified_by": "audit_reviewer",
                                "verified_at": datetime.now(timezone.utc).isoformat(),
                                "conflict_notes": "Discrepancy observed in CPU stepping.",
                            }
                        ],
                    }
                ],
            }
        )
        res = await seed_catalog(session, conflict_update)
        assert res.effective_statuses["82X700EDUS"] == "partial"

        cfg = (
            await session.execute(
                select(ProductConfiguration).where(
                    ProductConfiguration.manufacturer_sku == "82X700EDUS"
                )
            )
        ).scalar_one()
        spec = (
            await session.execute(
                select(ProductSpecification).where(
                    ProductSpecification.configuration_id == cfg.id
                )
            )
        ).scalar_one()
        prov_rows = (
            await session.execute(
                select(SpecificationProvenance).where(
                    SpecificationProvenance.configuration_id == cfg.id
                )
            )
        ).scalars().all()
        effective = compute_effective_verification_status(spec, prov_rows)
        assert effective.has_unresolved_conflicts is True
        assert effective.conflicting_fields == frozenset({"cpu_model"})
        assert "cpu_model" not in effective.verified_fields
        assert {"ram_gb", "storage_gb"} <= effective.verified_fields


@pytest.mark.asyncio
async def test_seed_transaction_rolls_back_on_invalid_reference(
    test_settings: Settings,
) -> None:
    """An error mid-seed must roll back the entire transaction cleanly."""
    dataset = load_seed_dataset(DEFAULT_SEED_FILE)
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
