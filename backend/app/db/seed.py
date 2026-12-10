"""Idempotent asynchronous seed loader for the curated verified laptop catalogue."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import create_engine_from_settings, create_session_factory
from app.models.catalog import (
    Manufacturer,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
)
from app.models.provenance import ManufacturerSourceDocument, SpecificationProvenance
from app.schemas.seed import (
    ALL_SPECIFICATION_FIELDS,
    CatalogSeedDataset,
    ProductConfigurationSeed,
)
from app.services.provenance import EffectiveStatus, compute_effective_verification_status

logger = logging.getLogger(__name__)

DEFAULT_SEED_FILE = (
    Path(__file__).resolve().parents[1] / "seed_data" / "curated_laptops.json"
)

_STATUS_STRENGTH: dict[str, int] = {
    "unverified": 0,
    "deprecated": 1,
    "conflicting": 2,
    "partial": 3,
    "verified": 4,
}


@dataclass
class SeedSummary:
    """Counts and effective statuses produced by a seed run."""

    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: int = 0
    effective_statuses: dict[str, EffectiveStatus] = field(default_factory=dict)


def load_seed_dataset(path: Path = DEFAULT_SEED_FILE) -> CatalogSeedDataset:
    """Load and Pydantic-validate a curated catalogue JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return CatalogSeedDataset.model_validate(raw)


async def _upsert_manufacturer(
    session: AsyncSession,
    name: str,
    support_portal_url: str | None,
    summary: SeedSummary,
) -> Manufacturer:
    stmt = select(Manufacturer).where(Manufacturer.name == name)
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is None:
        obj = Manufacturer(name=name, support_portal_url=support_portal_url)
        session.add(obj)
        await session.flush()
        summary.inserted += 1
        return obj

    if support_portal_url is not None and existing.support_portal_url != support_portal_url:
        existing.support_portal_url = support_portal_url
        summary.updated += 1
    else:
        summary.unchanged += 1
    return existing


async def _upsert_family(
    session: AsyncSession,
    manufacturer_id,
    family_name: str,
    series: str | None,
    model_year: int | None,
    category: str,
    summary: SeedSummary,
) -> ProductFamily:
    stmt = select(ProductFamily).where(
        ProductFamily.manufacturer_id == manufacturer_id,
        ProductFamily.family_name == family_name,
    )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is None:
        obj = ProductFamily(
            manufacturer_id=manufacturer_id,
            family_name=family_name,
            series=series,
            model_year=model_year,
            category=category,
        )
        session.add(obj)
        await session.flush()
        summary.inserted += 1
        return obj

    changed = False
    if series is not None and existing.series != series:
        existing.series = series
        changed = True
    if model_year is not None and existing.model_year != model_year:
        existing.model_year = model_year
        changed = True
    if existing.category != category:
        existing.category = category
        changed = True
    if changed:
        summary.updated += 1
    else:
        summary.unchanged += 1
    return existing


async def _upsert_source_document(
    session: AsyncSession,
    manufacturer_id,
    document_title: str,
    source_type: str,
    source_url: str,
    document_scope: str,
    retrieved_at,
    notes: str | None,
    summary: SeedSummary,
) -> ManufacturerSourceDocument:
    stmt = select(ManufacturerSourceDocument).where(
        ManufacturerSourceDocument.manufacturer_id == manufacturer_id,
        ManufacturerSourceDocument.source_url == source_url,
    )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is None:
        obj = ManufacturerSourceDocument(
            manufacturer_id=manufacturer_id,
            document_title=document_title,
            source_type=source_type,
            source_url=source_url,
            document_scope=document_scope,
            retrieved_at=retrieved_at,
            notes=notes,
        )
        session.add(obj)
        await session.flush()
        summary.inserted += 1
        return obj

    changed = False
    for attr, val in (
        ("document_title", document_title),
        ("source_type", source_type),
        ("document_scope", document_scope),
        ("notes", notes),
    ):
        if val is not None and getattr(existing, attr) != val:
            setattr(existing, attr, val)
            changed = True
    if changed:
        summary.updated += 1
    else:
        summary.unchanged += 1
    return existing


async def _upsert_configuration(
    session: AsyncSession,
    manufacturer_id,
    family_id,
    cfg_seed: ProductConfigurationSeed,
    summary: SeedSummary,
) -> ProductConfiguration:
    if cfg_seed.region_code is None:
        stmt = select(ProductConfiguration).where(
            ProductConfiguration.manufacturer_id == manufacturer_id,
            ProductConfiguration.identifier_type == cfg_seed.identifier_type,
            ProductConfiguration.manufacturer_sku == cfg_seed.manufacturer_sku,
            ProductConfiguration.region_code.is_(None),
        )
    else:
        stmt = select(ProductConfiguration).where(
            ProductConfiguration.manufacturer_id == manufacturer_id,
            ProductConfiguration.identifier_type == cfg_seed.identifier_type,
            ProductConfiguration.manufacturer_sku == cfg_seed.manufacturer_sku,
            ProductConfiguration.region_code == cfg_seed.region_code,
        )

    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is None:
        obj = ProductConfiguration(
            manufacturer_id=manufacturer_id,
            family_id=family_id,
            canonical_name=cfg_seed.canonical_name,
            manufacturer_sku=cfg_seed.manufacturer_sku,
            identifier_type=cfg_seed.identifier_type,
            region_code=cfg_seed.region_code,
            is_active=cfg_seed.is_active,
        )
        session.add(obj)
        await session.flush()
        summary.inserted += 1
        return obj

    changed = False
    if existing.canonical_name != cfg_seed.canonical_name:
        existing.canonical_name = cfg_seed.canonical_name
        changed = True
    if existing.is_active != cfg_seed.is_active:
        existing.is_active = cfg_seed.is_active
        changed = True
    if changed:
        summary.updated += 1
    else:
        summary.unchanged += 1
    return existing


async def _upsert_specification(
    session: AsyncSession,
    configuration_id,
    cfg_seed: ProductConfigurationSeed,
    existing_effective_status: EffectiveStatus | None,
    summary: SeedSummary,
) -> ProductSpecification:
    stmt = select(ProductSpecification).where(
        ProductSpecification.configuration_id == configuration_id
    )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    spec_data = cfg_seed.specifications.model_dump()

    if existing is None:
        obj = ProductSpecification(configuration_id=configuration_id, **spec_data)
        session.add(obj)
        await session.flush()
        summary.inserted += 1
        return obj

    # Guard: do not overwrite verified specs with weaker/unverified incoming provenance
    has_conflict = any(p.verification_status == "conflicting" for p in cfg_seed.provenance)
    incoming_best = max(
        _STATUS_STRENGTH[p.verification_status] for p in cfg_seed.provenance
    )
    if (
        existing_effective_status == "verified"
        and not has_conflict
        and incoming_best < _STATUS_STRENGTH["verified"]
    ):
        logger.warning(
            "Skipping spec overwrite for %s: incoming evidence is weaker than verified.",
            cfg_seed.manufacturer_sku,
        )
        summary.unchanged += 1
        return existing

    changed = False
    for field_name in ALL_SPECIFICATION_FIELDS:
        new_val = spec_data[field_name]
        # Never overwrite an existing populated value with None
        if new_val is not None and getattr(existing, field_name) != new_val:
            setattr(existing, field_name, new_val)
            changed = True

    if changed:
        summary.updated += 1
    else:
        summary.unchanged += 1
    return existing


async def seed_catalog(
    session: AsyncSession,
    dataset: CatalogSeedDataset,
) -> SeedSummary:
    """Idempotently seed manufacturers, families, docs, configurations, specs, and provenance."""
    summary = SeedSummary()
    manufacturers_by_name: dict[str, Manufacturer] = {}
    families_by_key: dict[tuple[str, str], ProductFamily] = {}
    docs_by_key: dict[tuple[str, str], ManufacturerSourceDocument] = {}

    for m_seed in dataset.manufacturers:
        m_obj = await _upsert_manufacturer(
            session,
            m_seed.name,
            str(m_seed.support_portal_url) if m_seed.support_portal_url else None,
            summary,
        )
        manufacturers_by_name[m_seed.name] = m_obj

    for f_seed in dataset.families:
        m_obj = manufacturers_by_name.get(f_seed.manufacturer_name)
        if m_obj is None:
            raise ValueError(
                f"Unknown manufacturer_name in family: {f_seed.manufacturer_name}"
            )
        f_obj = await _upsert_family(
            session,
            m_obj.id,
            f_seed.family_name,
            f_seed.series,
            f_seed.model_year,
            f_seed.category,
            summary,
        )
        families_by_key[(f_seed.manufacturer_name, f_seed.family_name)] = f_obj

    for d_seed in dataset.source_documents:
        m_obj = manufacturers_by_name.get(d_seed.manufacturer_name)
        if m_obj is None:
            raise ValueError(
                f"Unknown manufacturer_name in source_document: {d_seed.manufacturer_name}"
            )
        url_str = str(d_seed.source_url)
        d_obj = await _upsert_source_document(
            session,
            m_obj.id,
            d_seed.document_title,
            d_seed.source_type,
            url_str,
            d_seed.document_scope,
            d_seed.retrieved_at,
            d_seed.notes,
            summary,
        )
        docs_by_key[(d_seed.manufacturer_name, url_str)] = d_obj

    for cfg_seed in dataset.configurations:
        m_obj = manufacturers_by_name.get(cfg_seed.manufacturer_name)
        f_obj = families_by_key.get((cfg_seed.manufacturer_name, cfg_seed.family_name))
        if m_obj is None or f_obj is None:
            raise ValueError(
                f"Missing manufacturer or family for configuration {cfg_seed.manufacturer_sku}"
            )

        cfg_obj = await _upsert_configuration(session, m_obj.id, f_obj.id, cfg_seed, summary)

        existing_prov_rows = (
            await session.execute(
                select(SpecificationProvenance).where(
                    SpecificationProvenance.configuration_id == cfg_obj.id
                )
            )
        ).scalars().all()
        existing_spec = (
            await session.execute(
                select(ProductSpecification).where(
                    ProductSpecification.configuration_id == cfg_obj.id
                )
            )
        ).scalar_one_or_none()
        existing_effective = (
            compute_effective_verification_status(existing_spec, existing_prov_rows).effective_status
            if existing_prov_rows
            else None
        )

        spec_obj = await _upsert_specification(
            session, cfg_obj.id, cfg_seed, existing_effective, summary
        )

        for p_seed in cfg_seed.provenance:
            doc_key = (cfg_seed.manufacturer_name, str(p_seed.source_url))
            doc_obj = docs_by_key.get(doc_key)
            if doc_obj is None:
                raise ValueError(f"Referenced source_document not found: {doc_key}")

            existing_p = next(
                (
                    r
                    for r in existing_prov_rows
                    if r.source_document_id == doc_obj.id
                    and r.verification_status != "deprecated"
                ),
                None,
            )

            if existing_p is None:
                new_p = SpecificationProvenance(
                    manufacturer_id=m_obj.id,
                    configuration_id=cfg_obj.id,
                    source_document_id=doc_obj.id,
                    verification_status=p_seed.verification_status,
                    verified_fields_json=p_seed.verified_fields,
                    conflicting_fields_json=p_seed.conflicting_fields,
                    verified_by=p_seed.verified_by,
                    verified_at=p_seed.verified_at,
                    conflict_notes=p_seed.conflict_notes,
                )
                session.add(new_p)
                await session.flush()
                existing_prov_rows.append(new_p)
                summary.inserted += 1
            else:
                # Status-transition rules for existing active provenance rows:
                # 1. A genuine new 'conflicting' report must ALWAYS be recordable and must
                #    never be blocked by weaker-evidence downgrade protection.
                # 2. When recording a conflict, preserve existing verified_fields_json for
                #    unaffected fields (effective_status calculation subtracts
                #    conflicting_fields_json from verified_fields_json).
                # 3. For non-conflicting updates, block downgrades to weaker statuses
                #    (e.g., verified -> partial/unverified).
                is_conflict_update = p_seed.verification_status == "conflicting"
                if (
                    not is_conflict_update
                    and _STATUS_STRENGTH[p_seed.verification_status]
                    < _STATUS_STRENGTH[existing_p.verification_status]
                ):
                    summary.unchanged += 1
                    continue

                changed = False
                if existing_p.verification_status != p_seed.verification_status:
                    existing_p.verification_status = p_seed.verification_status
                    changed = True

                target_verified_fields = (
                    list(
                        dict.fromkeys(
                            [*(existing_p.verified_fields_json or []), *p_seed.verified_fields]
                        )
                    )
                    if is_conflict_update
                    else p_seed.verified_fields
                )
                if existing_p.verified_fields_json != target_verified_fields:
                    existing_p.verified_fields_json = target_verified_fields
                    changed = True

                if existing_p.conflicting_fields_json != p_seed.conflicting_fields:
                    existing_p.conflicting_fields_json = p_seed.conflicting_fields
                    changed = True
                if existing_p.conflict_notes != p_seed.conflict_notes:
                    existing_p.conflict_notes = p_seed.conflict_notes
                    changed = True
                if changed:
                    summary.updated += 1
                else:
                    summary.unchanged += 1

        effective = compute_effective_verification_status(spec_obj, existing_prov_rows)
        summary.effective_statuses[cfg_seed.manufacturer_sku] = effective.effective_status

    return summary


async def run_seed(seed_file: Path = DEFAULT_SEED_FILE) -> SeedSummary:
    """Run idempotent catalog seeding against the configured database."""
    settings = get_settings()
    dataset = load_seed_dataset(seed_file)
    engine = create_engine_from_settings(settings)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            async with session.begin():
                summary = await seed_catalog(session, dataset)
        logger.info(
            "Seed complete (db=%s): inserted=%d updated=%d unchanged=%d rejected=%d",
            settings.POSTGRES_DB,
            summary.inserted,
            summary.updated,
            summary.unchanged,
            summary.rejected,
        )
        return summary
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    result = asyncio.run(run_seed())
    print(
        f"inserted={result.inserted} updated={result.updated} "
        f"unchanged={result.unchanged} rejected={result.rejected}"
    )
    for sku, status in result.effective_statuses.items():
        print(f"  {sku}: {status}")
