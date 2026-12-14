"""Pydantic v2 schemas for Kapruka listings, offers, price history, and admin sync."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PriceObservationResponse(BaseModel):
    """Serialized price and availability snapshot with freshness metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    price_amount: Decimal
    compare_at_price: Decimal | None = None
    currency: str
    availability_status: Literal["in_stock", "out_of_stock", "unknown"]
    stock_level: str | None = None
    observed_at: datetime
    age_hours: float
    is_stale: bool
    freshness_tier: Literal["fresh", "historical", "older_historical"] = "fresh"


class RetailerListingResponse(BaseModel):
    """Serialized retailer listing with optional latest observation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    retailer_name: str
    external_product_id: str
    configuration_id: uuid.UUID | None = None
    match_status: Literal[
        "matched_verified", "candidate_review", "unmatched", "rejected"
    ]
    listing_title: str
    product_url: str
    vendor_name: str | None = None
    island_wide_delivery: bool | None = None
    is_active: bool
    last_seen_at: datetime
    latest_observation: PriceObservationResponse | None = None


class PriceHistoryResponse(BaseModel):
    """Historical price and availability timeline for a single listing."""

    listing_id: uuid.UUID
    external_product_id: str
    listing_title: str
    observations: list[PriceObservationResponse]


class KaprukaSyncRequest(BaseModel):
    """Optional parameters for an admin-triggered read-only Kapruka MCP sync."""

    model_config = ConfigDict(extra="forbid")

    queries: list[str] = Field(default=["laptop"], min_length=1, max_length=5)
    limit_per_query: int = Field(default=20, ge=1, le=50)
    refresh_matched: bool = True
    refresh_candidates: bool = False
    candidate_refresh_limit: int = Field(default=10, ge=1, le=20)
    fetch_candidate_details: bool = False


class KaprukaSyncResponse(BaseModel):
    """Summary returned after a Kapruka MCP sync run."""

    sync_log_id: uuid.UUID
    status: str
    requests_made: int
    products_retrieved: int
    listings_inserted: int
    listings_updated: int
    observations_inserted: int
    candidate_review_count: int
    error_summary: str | None = None


class ListingMatchRequest(BaseModel):
    """Explicit admin decision matching or rejecting a retailer listing."""

    model_config = ConfigDict(extra="forbid")

    match_status: Literal[
        "matched_verified", "rejected", "unmatched", "candidate_review"
    ]
    configuration_id: uuid.UUID | None = None
    actor: str = Field(default="local_admin", min_length=1, max_length=100)
    notes: str | None = Field(default=None, max_length=500)
