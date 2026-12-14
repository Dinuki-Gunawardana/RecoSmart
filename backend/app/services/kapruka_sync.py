"""Read-only Kapruka MCP synchronization coordinator with overlap and transaction safety."""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.integrations.kapruka_mcp.client import KaprukaMCPClient
from app.integrations.kapruka_mcp.exceptions import (
    KaprukaMCPError,
    KaprukaRateLimitError,
)
from app.integrations.kapruka_mcp.normalizer import is_likely_laptop_candidate
from app.integrations.kapruka_mcp.schemas import NormalizedKaprukaListing
from app.models.retailer import SyncLog
from app.repositories.retailer import RetailerRepository

logger = logging.getLogger(__name__)

_SYNC_LOCK = asyncio.Lock()


class SyncConflictError(Exception):
    """Raised when a Kapruka sync job is already running."""


@dataclass(frozen=True)
class KaprukaSyncReport:
    """Summary of a completed or failed Kapruka sync run."""

    sync_log_id: uuid.UUID
    status: str
    requests_made: int
    products_retrieved: int
    listings_inserted: int
    listings_updated: int
    observations_inserted: int
    candidate_review_count: int
    error_summary: str | None = None


async def run_kapruka_sync(
    session_factory: async_sessionmaker[AsyncSession],
    mcp_client: KaprukaMCPClient,
    *,
    queries: list[str] | None = None,
    limit_per_query: int = 20,
    refresh_matched: bool = True,
    refresh_candidates: bool = False,
    candidate_refresh_limit: int = 10,
    fetch_candidate_details: bool = False,
    trigger_type: str = "manual",
) -> KaprukaSyncReport:
    """Execute a read-only Kapruka MCP sync with safe transaction boundaries."""
    if _SYNC_LOCK.locked():
        raise SyncConflictError("A Kapruka sync job is already in progress.")

    async with _SYNC_LOCK:
        search_queries = queries or ["laptop"]
        async with session_factory() as log_session:
            async with log_session.begin():
                log_repo = RetailerRepository(log_session)
                if await log_repo.has_running_sync():
                    raise SyncConflictError("A Kapruka sync job is already running.")
                sync_log = await log_repo.create_sync_log(trigger_type=trigger_type)
                sync_log_id = sync_log.id

        start_requests = mcp_client.requests_made
        listings_inserted = 0
        listings_updated = 0
        observations_inserted = 0
        products_retrieved = 0
        candidate_review_count = 0

        try:
            async with session_factory() as data_session:
                async with data_session.begin():
                    repo = RetailerRepository(data_session)
                    collected: dict[str, NormalizedKaprukaListing] = {}

                    # 1. Search for candidate laptop listings (bounded, 1 page per query by default)
                    for query in search_queries:
                        search_res = await mcp_client.search_products(
                            query, limit=limit_per_query, currency="LKR"
                        )
                        for item in search_res.items:
                            if not is_likely_laptop_candidate(
                                item.listing_title, item.category_name
                            ):
                                continue
                            if fetch_candidate_details:
                                detail_items = await mcp_client.get_product(
                                    item.parent_product_id, currency="LKR"
                                )
                                for d_item in detail_items:
                                    collected[d_item.external_product_id] = d_item
                            else:
                                collected[item.external_product_id] = item

                    # 2. Refresh existing matched_verified Kapruka listings directly via get_product
                    if refresh_matched:
                        matched = await repo.list_active_matched_listings(
                            retailer_name="kapruka"
                        )
                        seen_parents: set[str] = set()
                        for m_listing in matched:
                            parent_id = m_listing.external_product_id.split("::", 1)[0]
                            if parent_id in seen_parents:
                                continue
                            seen_parents.add(parent_id)
                            detail_items = await mcp_client.get_product(
                                parent_id, currency="LKR"
                            )
                            for d_item in detail_items:
                                collected[d_item.external_product_id] = d_item

                    # 3. Optional safe refresh for stale candidate_review listings
                    if refresh_candidates:
                        candidates = await repo.list_active_candidate_listings(
                            retailer_name="kapruka",
                            limit=candidate_refresh_limit,
                        )
                        seen_candidate_parents: set[str] = {
                            item.parent_product_id for item in collected.values()
                        }
                        for c_listing in candidates:
                            parent_id = c_listing.external_product_id.split("::", 1)[0]
                            if parent_id in seen_candidate_parents:
                                continue
                            seen_candidate_parents.add(parent_id)
                            try:
                                detail_items = await mcp_client.get_product(
                                    parent_id, currency="LKR"
                                )
                                for d_item in detail_items:
                                    collected[d_item.external_product_id] = d_item
                            except KaprukaRateLimitError as exc:
                                logger.warning(
                                    "Stopping candidate refresh due to rate limit: %s",
                                    exc,
                                )
                                break
                            except KaprukaMCPError as exc:
                                # Preserve existing observations and availability on failure; do not retry.
                                logger.warning(
                                    "Candidate refresh skipped for %s (%s): %s",
                                    parent_id,
                                    type(exc).__name__,
                                    exc,
                                )

                    products_retrieved = len(collected)
                    observed_at = datetime.now(timezone.utc)

                    for normalized in collected.values():
                        listing, action = await repo.upsert_kapruka_listing(
                            normalized, seen_at=observed_at
                        )
                        if action == "inserted":
                            listings_inserted += 1
                        else:
                            listings_updated += 1
                        if listing.match_status == "candidate_review":
                            candidate_review_count += 1

                        obs = await repo.insert_price_observation(
                            listing_id=listing.id,
                            sync_log_id=sync_log_id,
                            normalized=normalized,
                            observed_at=observed_at,
                        )
                        if obs is not None:
                            observations_inserted += 1

            requests_delta = mcp_client.requests_made - start_requests
            async with session_factory() as finalize_session:
                async with finalize_session.begin():
                    log_row = await finalize_session.get(SyncLog, sync_log_id)
                    if log_row is not None:
                        log_row.finished_at = datetime.now(timezone.utc)
                        log_row.status = "success"
                        log_row.requests_made = requests_delta
                        log_row.listings_checked = products_retrieved
                        log_row.observations_recorded = observations_inserted

            return KaprukaSyncReport(
                sync_log_id=sync_log_id,
                status="success",
                requests_made=requests_delta,
                products_retrieved=products_retrieved,
                listings_inserted=listings_inserted,
                listings_updated=listings_updated,
                observations_inserted=observations_inserted,
                candidate_review_count=candidate_review_count,
            )

        except Exception as exc:
            requests_delta = mcp_client.requests_made - start_requests
            safe_error = (
                str(exc)[:300]
                if isinstance(exc, KaprukaMCPError)
                else f"{type(exc).__name__} during Kapruka sync."
            )
            logger.warning("Kapruka sync %s failed: %s", sync_log_id, safe_error)
            async with session_factory() as fail_session:
                async with fail_session.begin():
                    log_row = await fail_session.get(SyncLog, sync_log_id)
                    if log_row is not None:
                        log_row.finished_at = datetime.now(timezone.utc)
                        log_row.status = "failed"
                        log_row.requests_made = requests_delta
                        log_row.error_summary = safe_error
            raise
