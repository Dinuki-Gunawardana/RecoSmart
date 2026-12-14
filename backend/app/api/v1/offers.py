"""Read-only API v1 endpoints for Kapruka listings, offers, and price history."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.catalog import ProductConfiguration
from app.repositories.retailer import RetailerRepository
from app.schemas.retailer import (
    PriceHistoryResponse,
    PriceObservationResponse,
    RetailerListingResponse,
)
from app.services.listings import (
    ListingNotFoundError,
    compute_freshness_tier,
    get_listing_with_latest_observation,
)

router = APIRouter(tags=["offers"])


def _to_observation_response(obs, *, freshness_hours: int) -> PriceObservationResponse:
    age_hours, is_stale, freshness_tier = compute_freshness_tier(
        obs.observed_at, freshness_threshold_hours=freshness_hours
    )
    return PriceObservationResponse(
        id=obs.id,
        price_amount=obs.price_amount,
        compare_at_price=obs.compare_at_price,
        currency=obs.currency,
        availability_status=obs.availability_status,
        stock_level=obs.stock_level,
        observed_at=obs.observed_at,
        age_hours=age_hours,
        is_stale=is_stale,
        freshness_tier=freshness_tier,
    )


def _to_listing_response(
    listing, latest_obs, *, freshness_hours: int
) -> RetailerListingResponse:
    return RetailerListingResponse(
        id=listing.id,
        retailer_name=listing.retailer_name,
        external_product_id=listing.external_product_id,
        configuration_id=listing.configuration_id,
        match_status=listing.match_status,
        listing_title=listing.listing_title,
        product_url=listing.product_url,
        vendor_name=listing.vendor_name,
        island_wide_delivery=listing.island_wide_delivery,
        is_active=listing.is_active,
        last_seen_at=listing.last_seen_at,
        latest_observation=(
            _to_observation_response(latest_obs, freshness_hours=freshness_hours)
            if latest_obs is not None
            else None
        ),
    )


@router.get(
    "/listings",
    response_model=list[RetailerListingResponse],
    summary="List stored Kapruka retailer listings",
)
async def list_retailer_listings(
    request: Request,
    match_status: Literal[
        "matched_verified", "candidate_review", "unmatched", "rejected"
    ]
    | None = None,
    configuration_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list[RetailerListingResponse]:
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    repo = RetailerRepository(db)
    listings = await repo.list_listings(
        match_status=match_status,
        configuration_id=configuration_id,
        active_only=True,
        limit=limit,
        offset=offset,
    )
    out: list[RetailerListingResponse] = []
    for item in listings:
        latest = await repo.get_latest_observation(item.id)
        out.append(
            _to_listing_response(
                item,
                latest,
                freshness_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS,
            )
        )
    return out


@router.get(
    "/listings/{listing_id}",
    response_model=RetailerListingResponse,
    summary="Retrieve a single Kapruka listing and its latest observation",
)
async def get_retailer_listing(
    listing_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> RetailerListingResponse:
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    try:
        listing, latest = await get_listing_with_latest_observation(db, listing_id)
    except ListingNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return _to_listing_response(
        listing,
        latest,
        freshness_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS,
    )


@router.get(
    "/listings/{listing_id}/price-history",
    response_model=PriceHistoryResponse,
    summary="Retrieve append-only historical price observations for a listing",
)
async def get_listing_price_history(
    listing_id: uuid.UUID,
    request: Request,
    days: int | None = Query(default=None, ge=1, le=365),
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> PriceHistoryResponse:
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    repo = RetailerRepository(db)
    listing = await repo.get_listing_by_id(listing_id)
    if listing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Retailer listing {listing_id} not found.",
        )
    observations = await repo.get_price_history(listing_id, days=days, limit=limit)
    return PriceHistoryResponse(
        listing_id=listing.id,
        external_product_id=listing.external_product_id,
        listing_title=listing.listing_title,
        observations=[
            _to_observation_response(
                obs, freshness_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS
            )
            for obs in observations
        ],
    )


@router.get(
    "/products/{config_id}/offers",
    response_model=list[RetailerListingResponse],
    summary="Retrieve verified Kapruka offers for a canonical product configuration",
)
async def get_configuration_offers(
    config_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> list[RetailerListingResponse]:
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    cfg = (
        await db.execute(
            select(ProductConfiguration.id).where(ProductConfiguration.id == config_id)
        )
    ).scalar_one_or_none()
    if cfg is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Product configuration {config_id} not found.",
        )
    repo = RetailerRepository(db)
    listings = await repo.list_listings(
        match_status="matched_verified",
        configuration_id=config_id,
        active_only=True,
        limit=50,
        offset=0,
    )
    out: list[RetailerListingResponse] = []
    for item in listings:
        latest = await repo.get_latest_observation(item.id)
        out.append(
            _to_listing_response(
                item,
                latest,
                freshness_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS,
            )
        )
    return out
