"""Service layer for retailer listing review, manual matching, and offer freshness."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.retailer import PriceObservation, RetailerListing
from app.repositories.retailer import RetailerRepository
from app.services.provenance import compute_effective_verification_status


class ListingNotFoundError(LookupError):
    """Raised when a requested retailer listing does not exist."""


class ConfigurationNotFoundError(LookupError):
    """Raised when a target product configuration does not exist."""


class InvalidMatchError(ValueError):
    """Raised when a manual matching request violates eligibility or validation rules."""


FreshnessTier = Literal["fresh", "historical", "older_historical"]

OLDER_HISTORICAL_DAYS = 30


def compute_freshness_tier(
    observed_at: datetime,
    *,
    freshness_threshold_hours: int = 24,
    older_historical_days: int = OLDER_HISTORICAL_DAYS,
    now: datetime | None = None,
) -> tuple[float, bool, FreshnessTier]:
    """Compute observation age in hours, staleness, and 3-tier freshness classification.

    - 0 to <=24 hours: 'fresh' (is_stale=False, eligible for current-price confirmation)
    - >24 hours to <=30 days: 'historical' (is_stale=True, not current)
    - >30 days: 'older_historical' (is_stale=True, retained only as older historical record)
    """
    ref_now = now if now is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    obs_utc = (
        observed_at.replace(tzinfo=timezone.utc)
        if observed_at.tzinfo is None
        else observed_at.astimezone(timezone.utc)
    )
    elapsed_seconds = max(0.0, (ref_now.astimezone(timezone.utc) - obs_utc).total_seconds())
    age_hours = round(elapsed_seconds / 3600.0, 2)

    fresh_limit_seconds = freshness_threshold_hours * 3600.0
    historical_limit_seconds = older_historical_days * 86400.0

    if elapsed_seconds <= fresh_limit_seconds:
        return age_hours, False, "fresh"
    if elapsed_seconds <= historical_limit_seconds:
        return age_hours, True, "historical"
    return age_hours, True, "older_historical"


def compute_staleness(
    observed_at: datetime,
    *,
    freshness_threshold_hours: int = 24,
    now: datetime | None = None,
) -> tuple[float, bool]:
    """Compute observation age in hours and whether it exceeds the freshness threshold."""
    age_hours, is_stale, _ = compute_freshness_tier(
        observed_at,
        freshness_threshold_hours=freshness_threshold_hours,
        now=now,
    )
    return age_hours, is_stale


async def match_listing_to_configuration(
    session: AsyncSession,
    *,
    listing_id: uuid.UUID,
    match_status: Literal["matched_verified", "rejected", "unmatched", "candidate_review"],
    configuration_id: uuid.UUID | None,
    actor: str,
    notes: str | None = None,
) -> RetailerListing:
    """Explicitly approve, reject, or unmatch a retailer listing with audit logging."""
    repo = RetailerRepository(session)
    listing = await repo.get_listing_by_id(listing_id)
    if listing is None:
        raise ListingNotFoundError(f"Retailer listing {listing_id} not found.")

    previous_status = listing.match_status
    previous_config_id = (
        str(listing.configuration_id) if listing.configuration_id else None
    )

    if match_status == "matched_verified":
        if configuration_id is None:
            raise InvalidMatchError(
                "configuration_id is required when match_status is 'matched_verified'."
            )
        cfg, spec, prov_rows = await repo.get_configuration_with_provenance(
            configuration_id
        )
        if cfg is None:
            raise ConfigurationNotFoundError(
                f"Product configuration {configuration_id} not found."
            )
        if not cfg.is_active:
            raise InvalidMatchError(
                f"Product configuration {configuration_id} is inactive."
            )
        effective = compute_effective_verification_status(spec, prov_rows)
        if not effective.eligible_for_discovery:
            raise InvalidMatchError(
                "Target configuration is not eligible for matching "
                f"(effective status: {effective.effective_status})."
            )
        listing.configuration_id = configuration_id
    elif match_status in {"candidate_review", "rejected", "unmatched"}:
        listing.configuration_id = None

    listing.match_status = match_status

    await repo.create_audit_log(
        actor=actor,
        action="match_retailer_listing",
        target_table="retailer_listings",
        target_id=listing.id,
        details_json={
            "previous_match_status": previous_status,
            "new_match_status": match_status,
            "previous_configuration_id": previous_config_id,
            "new_configuration_id": str(listing.configuration_id)
            if listing.configuration_id
            else None,
            "notes": notes,
        },
    )
    await session.flush()
    return listing


async def get_listing_with_latest_observation(
    session: AsyncSession,
    listing_id: uuid.UUID,
) -> tuple[RetailerListing, PriceObservation | None]:
    """Fetch a single retailer listing and its most recent price observation."""
    repo = RetailerRepository(session)
    listing = await repo.get_listing_by_id(listing_id)
    if listing is None:
        raise ListingNotFoundError(f"Retailer listing {listing_id} not found.")
    latest = await repo.get_latest_observation(listing.id)
    return listing, latest
