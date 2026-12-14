"""Asynchronous repository for retailer listings, price observations, sync logs, and audits."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations.kapruka_mcp.schemas import NormalizedKaprukaListing
from app.models.admin import AdminAuditLog
from app.models.catalog import ProductConfiguration, ProductSpecification
from app.models.provenance import SpecificationProvenance
from app.models.retailer import PriceObservation, RetailerListing, SyncLog


class RetailerRepository:
    """Async SQLAlchemy repository for retailer listings and append-only observations."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_listing_by_id(self, listing_id: uuid.UUID) -> RetailerListing | None:
        stmt = select(RetailerListing).where(RetailerListing.id == listing_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_listing_by_external_id(
        self, retailer_name: str, external_product_id: str
    ) -> RetailerListing | None:
        stmt = select(RetailerListing).where(
            RetailerListing.retailer_name == retailer_name,
            RetailerListing.external_product_id == external_product_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_listings(
        self,
        *,
        retailer_name: str = "kapruka",
        match_status: str | None = None,
        configuration_id: uuid.UUID | None = None,
        active_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> list[RetailerListing]:
        stmt = select(RetailerListing).where(
            RetailerListing.retailer_name == retailer_name
        )
        if active_only:
            stmt = stmt.where(RetailerListing.is_active.is_(True))
        if match_status is not None:
            stmt = stmt.where(RetailerListing.match_status == match_status)
        if configuration_id is not None:
            stmt = stmt.where(RetailerListing.configuration_id == configuration_id)
        stmt = (
            stmt.order_by(desc(RetailerListing.last_seen_at))
            .limit(limit)
            .offset(offset)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_active_matched_listings(
        self, *, retailer_name: str = "kapruka"
    ) -> list[RetailerListing]:
        return await self.list_listings(
            retailer_name=retailer_name,
            match_status="matched_verified",
            active_only=True,
            limit=200,
            offset=0,
        )

    async def list_active_candidate_listings(
        self, *, retailer_name: str = "kapruka", limit: int = 10
    ) -> list[RetailerListing]:
        """Return active candidate_review listings ordered oldest-seen first for safe refresh."""
        stmt = (
            select(RetailerListing)
            .where(
                RetailerListing.retailer_name == retailer_name,
                RetailerListing.match_status == "candidate_review",
                RetailerListing.is_active.is_(True),
            )
            .order_by(RetailerListing.last_seen_at.asc())
            .limit(max(1, limit))
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def upsert_kapruka_listing(
        self,
        normalized: NormalizedKaprukaListing,
        *,
        seen_at: datetime,
    ) -> tuple[RetailerListing, Literal["inserted", "updated"]]:
        """Insert a new candidate_review listing or update metadata without changing manual matches."""
        existing = await self.get_listing_by_external_id(
            "kapruka", normalized.external_product_id
        )
        if existing is None:
            listing = RetailerListing(
                retailer_name="kapruka",
                external_product_id=normalized.external_product_id,
                configuration_id=None,
                match_status="candidate_review",
                listing_title=normalized.listing_title,
                product_url=normalized.product_url,
                vendor_name=normalized.vendor_name,
                island_wide_delivery=normalized.island_wide_delivery,
                is_active=True,
                last_seen_at=seen_at,
            )
            self._session.add(listing)
            await self._session.flush()
            return listing, "inserted"

        # Preserve manually approved configuration_id and match_status!
        existing.listing_title = normalized.listing_title
        existing.product_url = normalized.product_url
        if normalized.vendor_name is not None:
            existing.vendor_name = normalized.vendor_name
        if normalized.island_wide_delivery is not None:
            existing.island_wide_delivery = normalized.island_wide_delivery
        existing.is_active = True
        existing.last_seen_at = seen_at
        await self._session.flush()
        return existing, "updated"

    async def insert_price_observation(
        self,
        *,
        listing_id: uuid.UUID,
        sync_log_id: uuid.UUID | None,
        normalized: NormalizedKaprukaListing,
        observed_at: datetime,
    ) -> PriceObservation | None:
        """Append a new PriceObservation if and only if a valid price is present."""
        if normalized.price_amount is None or normalized.currency is None:
            return None

        observation = PriceObservation(
            listing_id=listing_id,
            sync_log_id=sync_log_id,
            price_amount=normalized.price_amount,
            compare_at_price=normalized.compare_at_price,
            currency=normalized.currency,
            availability_status=normalized.availability_status,
            stock_level=normalized.stock_level,
            observed_at=observed_at,
        )
        self._session.add(observation)
        await self._session.flush()
        return observation

    async def get_latest_observation(
        self, listing_id: uuid.UUID
    ) -> PriceObservation | None:
        stmt = (
            select(PriceObservation)
            .where(PriceObservation.listing_id == listing_id)
            .order_by(desc(PriceObservation.observed_at))
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_price_history(
        self,
        listing_id: uuid.UUID,
        *,
        days: int | None = None,
        limit: int = 100,
    ) -> list[PriceObservation]:
        stmt = select(PriceObservation).where(
            PriceObservation.listing_id == listing_id
        )
        if days is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(days=days)
            stmt = stmt.where(PriceObservation.observed_at >= cutoff)
        stmt = stmt.order_by(desc(PriceObservation.observed_at)).limit(limit)
        return list((await self._session.execute(stmt)).scalars().all())

    async def has_running_sync(self, *, source: str = "kapruka_mcp") -> bool:
        stmt = (
            select(SyncLog.id)
            .where(SyncLog.source == source, SyncLog.status == "running")
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def create_sync_log(
        self, *, source: str = "kapruka_mcp", trigger_type: str = "manual"
    ) -> SyncLog:
        log = SyncLog(
            source=source,
            trigger_type=trigger_type,
            started_at=datetime.now(timezone.utc),
            status="running",
        )
        self._session.add(log)
        await self._session.flush()
        return log

    async def get_configuration_with_provenance(
        self, configuration_id: uuid.UUID
    ) -> tuple[
        ProductConfiguration | None,
        ProductSpecification | None,
        list[SpecificationProvenance],
    ]:
        cfg_stmt = select(ProductConfiguration).where(
            ProductConfiguration.id == configuration_id
        )
        cfg = (await self._session.execute(cfg_stmt)).scalar_one_or_none()
        if cfg is None:
            return None, None, []
        spec_stmt = select(ProductSpecification).where(
            ProductSpecification.configuration_id == configuration_id
        )
        spec = (await self._session.execute(spec_stmt)).scalar_one_or_none()
        prov_stmt = select(SpecificationProvenance).where(
            SpecificationProvenance.configuration_id == configuration_id
        )
        prov_rows = list((await self._session.execute(prov_stmt)).scalars().all())
        return cfg, spec, prov_rows

    async def create_audit_log(
        self,
        *,
        actor: str,
        action: str,
        target_table: str,
        target_id: uuid.UUID,
        details_json: dict[str, Any] | None = None,
    ) -> AdminAuditLog:
        entry = AdminAuditLog(
            actor=actor,
            action=action,
            target_table=target_table,
            target_id=target_id,
            details_json=details_json,
        )
        self._session.add(entry)
        await self._session.flush()
        return entry
