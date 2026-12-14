"""Structured product discovery, provenance masking, and comparison service."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.catalog import (
    Manufacturer,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
)
from app.models.provenance import SpecificationProvenance
from app.models.retailer import PriceObservation, RetailerListing
from app.services.listings import compute_freshness_tier
from app.services.provenance import (
    ALL_SPECIFICATION_FIELDS,
    compute_effective_verification_status,
)


@dataclass(frozen=True)
class VerifiedOfferInfo:
    """Latest Kapruka offer snapshot attached to a verified configuration."""

    listing_id: str
    retailer_name: str
    listing_title: str
    product_url: str
    price_amount: float
    currency: str
    availability_status: str
    observed_at: str
    age_hours: float
    is_stale: bool
    freshness_tier: str = "fresh"


@dataclass(frozen=True)
class VerifiedLaptopSummary:
    """Provenance-masked laptop configuration with source citations and offers."""

    configuration_id: str
    canonical_name: str
    manufacturer: str
    family: str
    manufacturer_sku: str
    identifier_type: str
    verification_status: str
    has_unresolved_conflicts: bool
    verified_specs: dict[str, Any]
    conflicting_fields: list[str]
    source_citations: list[dict[str, str]]
    offers: list[VerifiedOfferInfo]
    lowest_fresh_price_lkr: float | None
    budget_status: str = "not_applicable"
    price_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize summary to a JSON-safe dictionary."""
        return asdict(self)


def _mask_specs(
    spec: ProductSpecification | None,
    verified_fields: frozenset[str],
) -> dict[str, Any]:
    """Return only populated specification fields present in verified_fields."""
    if spec is None:
        return {}
    masked: dict[str, Any] = {}
    for field_name in sorted(ALL_SPECIFICATION_FIELDS):
        if field_name not in verified_fields:
            continue
        val = getattr(spec, field_name, None)
        if val is not None:
            masked[field_name] = float(val) if isinstance(val, Decimal) else val
    return masked


async def _load_latest_offers_by_config(
    session: AsyncSession,
    config_ids: list[uuid.UUID],
    *,
    freshness_threshold_hours: int,
) -> dict[uuid.UUID, list[VerifiedOfferInfo]]:
    """Fetch the latest PriceObservation per active matched_verified listing."""
    if not config_ids:
        return {}

    listings_stmt = select(RetailerListing).where(
        RetailerListing.configuration_id.in_(config_ids),
        RetailerListing.match_status == "matched_verified",
        RetailerListing.is_active.is_(True),
    )
    listings = (await session.execute(listings_stmt)).scalars().all()
    if not listings:
        return {}

    listing_ids = [lst.id for lst in listings]
    obs_stmt = (
        select(PriceObservation)
        .where(PriceObservation.listing_id.in_(listing_ids))
        .order_by(PriceObservation.listing_id, PriceObservation.observed_at.desc())
    )
    latest_obs_by_listing: dict[uuid.UUID, PriceObservation] = {}
    for obs in (await session.execute(obs_stmt)).scalars().all():
        if obs.listing_id not in latest_obs_by_listing:
            latest_obs_by_listing[obs.listing_id] = obs

    offers_by_config: dict[uuid.UUID, list[VerifiedOfferInfo]] = {}
    for lst in listings:
        if lst.configuration_id is None:
            continue
        obs = latest_obs_by_listing.get(lst.id)
        if obs is None:
            continue
        age_hours, is_stale, freshness_tier = compute_freshness_tier(
            obs.observed_at, freshness_threshold_hours=freshness_threshold_hours
        )
        offer = VerifiedOfferInfo(
            listing_id=str(lst.id),
            retailer_name=lst.retailer_name,
            listing_title=lst.listing_title,
            product_url=lst.product_url,
            price_amount=float(obs.price_amount),
            currency=obs.currency,
            availability_status=obs.availability_status,
            observed_at=obs.observed_at.isoformat(),
            age_hours=age_hours,
            is_stale=is_stale,
            freshness_tier=freshness_tier,
        )
        offers_by_config.setdefault(lst.configuration_id, []).append(offer)
    return offers_by_config


def _build_summary(
    config: ProductConfiguration,
    offers: list[VerifiedOfferInfo],
) -> VerifiedLaptopSummary | None:
    """Build a provenance-masked summary, or None if ineligible."""
    effective = compute_effective_verification_status(
        config.specification, list(config.provenance_records)
    )
    if not effective.eligible_for_discovery:
        return None

    masked_specs = _mask_specs(config.specification, effective.verified_fields)
    citations: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for row in config.provenance_records:
        if row.verification_status not in {"verified", "partial"}:
            continue
        src = row.source_document
        if src is not None and src.source_url not in seen_urls:
            seen_urls.add(src.source_url)
            citations.append(
                {
                    "title": src.document_title,
                    "url": src.source_url,
                    "source_type": src.source_type,
                    "document_scope": src.document_scope,
                }
            )

    fresh_lkr_prices = [
        o.price_amount
        for o in offers
        if not o.is_stale and o.currency.upper() == "LKR"
    ]
    lowest_fresh = min(fresh_lkr_prices) if fresh_lkr_prices else None

    return VerifiedLaptopSummary(
        configuration_id=str(config.id),
        canonical_name=config.canonical_name,
        manufacturer=config.manufacturer.name if config.manufacturer else "Unknown",
        family=config.family.family_name if config.family else "Unknown",
        manufacturer_sku=config.manufacturer_sku,
        identifier_type=config.identifier_type,
        verification_status=effective.effective_status,
        has_unresolved_conflicts=effective.has_unresolved_conflicts,
        verified_specs=masked_specs,
        conflicting_fields=sorted(effective.conflicting_fields),
        source_citations=citations,
        offers=offers,
        lowest_fresh_price_lkr=lowest_fresh,
    )


async def search_verified_laptops(
    session: AsyncSession,
    *,
    max_budget_lkr: float | None = None,
    min_ram_gb: int | None = None,
    min_storage_gb: int | None = None,
    cpu_brand: str | None = None,
    gpu_type: str | None = None,
    manufacturer: str | None = None,
    in_stock_only: bool = False,
    exclude_stale: bool = True,
    freshness_threshold_hours: int = 24,
    limit: int = 10,
) -> list[VerifiedLaptopSummary]:
    """Filter active configurations strictly against verified specs and fresh offers."""
    stmt = (
        select(ProductConfiguration)
        .join(Manufacturer, ProductConfiguration.manufacturer_id == Manufacturer.id)
        .join(ProductFamily, ProductConfiguration.family_id == ProductFamily.id)
        .options(
            selectinload(ProductConfiguration.manufacturer),
            selectinload(ProductConfiguration.family),
            selectinload(ProductConfiguration.specification),
            selectinload(ProductConfiguration.provenance_records).selectinload(
                SpecificationProvenance.source_document
            ),
        )
        .where(ProductConfiguration.is_active.is_(True))
    )
    if manufacturer:
        stmt = stmt.where(Manufacturer.name.ilike(manufacturer.strip()))

    configs = (await session.execute(stmt)).scalars().all()
    offers_by_config = await _load_latest_offers_by_config(
        session,
        [c.id for c in configs],
        freshness_threshold_hours=freshness_threshold_hours,
    )

    results: list[VerifiedLaptopSummary] = []
    for config in configs:
        summary = _build_summary(config, offers_by_config.get(config.id, []))
        if summary is None:
            continue

        specs = summary.verified_specs
        # Hard spec constraints must be satisfied by verified, non-null fields only
        if min_ram_gb is not None:
            ram = specs.get("ram_gb")
            if ram is None or int(ram) < min_ram_gb:
                continue
        if min_storage_gb is not None:
            storage = specs.get("storage_gb")
            if storage is None or int(storage) < min_storage_gb:
                continue
        if cpu_brand is not None:
            brand = specs.get("cpu_brand")
            if not isinstance(brand, str) or cpu_brand.strip().lower() not in brand.lower():
                continue
        if gpu_type is not None:
            gtype = specs.get("gpu_type")
            if not isinstance(gtype, str) or gtype.lower() != gpu_type.strip().lower():
                continue

        # Offer / budget / stock constraints
        # Historical (>24h) and older_historical (>30d) offers must NEVER confirm
        # current price or budget fit, even when exclude_stale=False.
        fresh_offers = [o for o in summary.offers if not o.is_stale]
        eligible_offers = (
            fresh_offers
            if exclude_stale
            else [o for o in summary.offers if o.freshness_tier != "older_historical"]
        )
        if in_stock_only:
            eligible_offers = [
                o for o in eligible_offers if o.availability_status == "in_stock"
            ]
            if not eligible_offers:
                continue

        budget_status = "not_applicable"
        price_note: str | None = None
        has_stale_only = bool(summary.offers) and not fresh_offers
        has_older_historical = bool(summary.offers) and all(
            o.freshness_tier == "older_historical" for o in summary.offers
        )

        if max_budget_lkr is not None:
            fresh_lkr_offers = [
                o for o in fresh_offers if o.currency.upper() == "LKR"
            ]
            if fresh_lkr_offers:
                within_budget = [
                    o for o in fresh_lkr_offers if o.price_amount <= max_budget_lkr
                ]
                if not within_budget:
                    continue
                budget_status = "within_budget"
            else:
                budget_status = "price_unavailable"
                if has_older_historical:
                    price_note = "Older historical retailer price (>30d) — budget fit not confirmed"
                elif has_stale_only:
                    price_note = "Historical retailer price (>24h) — budget fit not confirmed"
                else:
                    price_note = "Price unavailable — budget fit not confirmed"
        elif has_older_historical:
            price_note = "Older historical retailer price (>30d) — not a current offer"
        elif has_stale_only:
            price_note = "Historical retailer price (>24h) — current price unavailable"

        if budget_status != summary.budget_status or price_note != summary.price_note:
            summary = VerifiedLaptopSummary(
                configuration_id=summary.configuration_id,
                canonical_name=summary.canonical_name,
                manufacturer=summary.manufacturer,
                family=summary.family,
                manufacturer_sku=summary.manufacturer_sku,
                identifier_type=summary.identifier_type,
                verification_status=summary.verification_status,
                has_unresolved_conflicts=summary.has_unresolved_conflicts,
                verified_specs=summary.verified_specs,
                conflicting_fields=summary.conflicting_fields,
                source_citations=summary.source_citations,
                offers=summary.offers,
                lowest_fresh_price_lkr=summary.lowest_fresh_price_lkr,
                budget_status=budget_status,
                price_note=price_note,
            )

        results.append(summary)

    # Prioritize confirmed within-budget priced matches ahead of unpriced spec matches
    results.sort(key=lambda item: (0 if item.lowest_fresh_price_lkr is not None else 1))
    return results[: max(1, limit)]


async def get_laptop_details(
    session: AsyncSession,
    configuration_id: uuid.UUID,
    *,
    freshness_threshold_hours: int = 24,
) -> VerifiedLaptopSummary | None:
    """Return provenance-masked details and latest offers for one configuration."""
    stmt = (
        select(ProductConfiguration)
        .options(
            selectinload(ProductConfiguration.manufacturer),
            selectinload(ProductConfiguration.family),
            selectinload(ProductConfiguration.specification),
            selectinload(ProductConfiguration.provenance_records).selectinload(
                SpecificationProvenance.source_document
            ),
        )
        .where(
            ProductConfiguration.id == configuration_id,
            ProductConfiguration.is_active.is_(True),
        )
    )
    config = (await session.execute(stmt)).scalar_one_or_none()
    if config is None:
        return None
    offers_by_config = await _load_latest_offers_by_config(
        session, [config.id], freshness_threshold_hours=freshness_threshold_hours
    )
    return _build_summary(config, offers_by_config.get(config.id, []))


async def compare_laptops(
    session: AsyncSession,
    configuration_ids: list[uuid.UUID],
    *,
    freshness_threshold_hours: int = 24,
) -> dict[str, Any]:
    """Compare 2 to 4 eligible laptop configurations side-by-side."""
    unique_ids = list(dict.fromkeys(configuration_ids))
    if not (2 <= len(unique_ids) <= 4):
        raise ValueError("Comparison requires between 2 and 4 unique configuration IDs.")

    items: list[VerifiedLaptopSummary] = []
    for cid in unique_ids:
        detail = await get_laptop_details(
            session, cid, freshness_threshold_hours=freshness_threshold_hours
        )
        if detail is None:
            raise LookupError(f"Eligible configuration '{cid}' not found.")
        items.append(detail)

    highlights: dict[str, Any] = {}
    ram_candidates = [
        (it.canonical_name, it.verified_specs["ram_gb"])
        for it in items
        if "ram_gb" in it.verified_specs
    ]
    if ram_candidates:
        highlights["highest_verified_ram"] = max(ram_candidates, key=lambda x: x[1])[0]

    storage_candidates = [
        (it.canonical_name, it.verified_specs["storage_gb"])
        for it in items
        if "storage_gb" in it.verified_specs
    ]
    if storage_candidates:
        highlights["highest_verified_storage"] = max(
            storage_candidates, key=lambda x: x[1]
        )[0]

    weight_candidates = [
        (it.canonical_name, it.verified_specs["weight_kg"])
        for it in items
        if "weight_kg" in it.verified_specs
    ]
    if weight_candidates:
        highlights["lightest_verified"] = min(weight_candidates, key=lambda x: x[1])[0]

    price_candidates = [
        (it.canonical_name, it.lowest_fresh_price_lkr)
        for it in items
        if it.lowest_fresh_price_lkr is not None
    ]
    if price_candidates:
        highlights["lowest_fresh_price_lkr"] = min(
            price_candidates, key=lambda x: x[1]
        )[0]

    partial_caveats = [
        it.canonical_name for it in items if it.verification_status == "partial"
    ]
    return {
        "configurations": [it.to_dict() for it in items],
        "highlights": highlights,
        "partial_verification_caveats": partial_caveats,
    }
