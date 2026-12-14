"""Admin API v1 endpoints for Kapruka sync, candidate review, and manual matching.

Security Note:
    Authentication/authorization is not yet implemented in this local-development
    stage. Do not expose `/api/v1/admin/*` endpoints publicly without adding
    authentication middleware or network-level access controls.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.integrations.kapruka_mcp.client import KaprukaMCPClient
from app.integrations.kapruka_mcp.exceptions import (
    KaprukaMCPError,
    KaprukaRateLimitError,
    KaprukaTimeoutError,
)
from app.repositories.retailer import RetailerRepository
from app.schemas.retailer import (
    KaprukaSyncRequest,
    KaprukaSyncResponse,
    ListingMatchRequest,
    PriceObservationResponse,
    RetailerListingResponse,
)
from app.services.kapruka_sync import SyncConflictError, run_kapruka_sync
from app.services.listings import (
    ConfigurationNotFoundError,
    InvalidMatchError,
    ListingNotFoundError,
    compute_freshness_tier,
    match_listing_to_configuration,
)

router = APIRouter(prefix="/admin", tags=["admin"])


def get_kapruka_client(request: Request) -> KaprukaMCPClient:
    """Provide the shared KaprukaMCPClient from app.state (overridable in tests)."""
    client = getattr(request.app.state, "kapruka_client", None)
    if isinstance(client, KaprukaMCPClient):
        return client
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    return KaprukaMCPClient(
        endpoint=settings.KAPRUKA_MCP_ENDPOINT,
        timeout_seconds=settings.KAPRUKA_MCP_TIMEOUT_SECONDS,
        max_requests_per_minute=settings.KAPRUKA_MCP_MAX_REQUESTS_PER_MINUTE,
        detail_cache_ttl_seconds=settings.KAPRUKA_DETAIL_CACHE_TTL_SECONDS,
    )


def _serialize_listing(
    listing,
    latest_obs,
    *,
    freshness_hours: int,
) -> RetailerListingResponse:
    obs_resp = None
    if latest_obs is not None:
        age_hours, is_stale, freshness_tier = compute_freshness_tier(
            latest_obs.observed_at, freshness_threshold_hours=freshness_hours
        )
        obs_resp = PriceObservationResponse(
            id=latest_obs.id,
            price_amount=latest_obs.price_amount,
            compare_at_price=latest_obs.compare_at_price,
            currency=latest_obs.currency,
            availability_status=latest_obs.availability_status,
            stock_level=latest_obs.stock_level,
            observed_at=latest_obs.observed_at,
            age_hours=age_hours,
            is_stale=is_stale,
            freshness_tier=freshness_tier,
        )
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
        latest_observation=obs_resp,
    )


@router.post(
    "/sync/kapruka",
    response_model=KaprukaSyncResponse,
    summary="Trigger a read-only Kapruka MCP product sync",
)
async def sync_kapruka(
    request: Request,
    payload: KaprukaSyncRequest | None = None,
    mcp_client: KaprukaMCPClient = Depends(get_kapruka_client),
) -> KaprukaSyncResponse:
    """Run an explicit, bounded, read-only Kapruka MCP sync."""
    body = payload or KaprukaSyncRequest()
    session_factory = request.app.state.session_factory
    try:
        report = await run_kapruka_sync(
            session_factory,
            mcp_client,
            queries=body.queries,
            limit_per_query=body.limit_per_query,
            refresh_matched=body.refresh_matched,
            refresh_candidates=body.refresh_candidates,
            candidate_refresh_limit=body.candidate_refresh_limit,
            fetch_candidate_details=body.fetch_candidate_details,
            trigger_type="manual",
        )
    except SyncConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except KaprukaRateLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc
    except KaprukaTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
        ) from exc
    except KaprukaMCPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return KaprukaSyncResponse(
        sync_log_id=report.sync_log_id,
        status=report.status,
        requests_made=report.requests_made,
        products_retrieved=report.products_retrieved,
        listings_inserted=report.listings_inserted,
        listings_updated=report.listings_updated,
        observations_inserted=report.observations_inserted,
        candidate_review_count=report.candidate_review_count,
        error_summary=report.error_summary,
    )


@router.get(
    "/listings/review",
    response_model=list[RetailerListingResponse],
    summary="List retailer listings awaiting or matching review status",
)
async def list_review_candidates(
    request: Request,
    match_status: Literal[
        "candidate_review", "matched_verified", "unmatched", "rejected"
    ] = "candidate_review",
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list[RetailerListingResponse]:
    """Retrieve Kapruka listings filtered by match_status (default: candidate_review)."""
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    repo = RetailerRepository(db)
    listings = await repo.list_listings(
        match_status=match_status,
        active_only=True,
        limit=limit,
        offset=offset,
    )
    results: list[RetailerListingResponse] = []
    for item in listings:
        latest = await repo.get_latest_observation(item.id)
        results.append(
            _serialize_listing(
                item,
                latest,
                freshness_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS,
            )
        )
    return results


@router.post(
    "/listings/{listing_id}/match",
    response_model=RetailerListingResponse,
    summary="Explicitly match or reject a Kapruka listing",
)
async def match_listing(
    listing_id: uuid.UUID,
    payload: ListingMatchRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> RetailerListingResponse:
    """Approve a match to a verified ProductConfiguration, or reject/unmatch."""
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    try:
        async with db.begin():
            listing = await match_listing_to_configuration(
                db,
                listing_id=listing_id,
                match_status=payload.match_status,
                configuration_id=payload.configuration_id,
                actor=payload.actor,
                notes=payload.notes,
            )
            latest = await RetailerRepository(db).get_latest_observation(listing.id)
    except (ListingNotFoundError, ConfigurationNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except InvalidMatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    return _serialize_listing(
        listing,
        latest,
        freshness_hours=settings.KAPRUKA_FRESHNESS_THRESHOLD_HOURS,
    )
