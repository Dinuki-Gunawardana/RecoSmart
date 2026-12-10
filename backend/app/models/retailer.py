"""Retailer, price observation, and synchronization log ORM models."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    DDL,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.catalog import ProductConfiguration


PRICE_OBSERVATION_IMMUTABLE_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION prevent_price_observations_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'price_observations is append-only; updates and deletes are prohibited';
END;
$$ LANGUAGE plpgsql;
"""

PRICE_OBSERVATION_DROP_TRIGGER_SQL = (
    "DROP TRIGGER IF EXISTS trg_price_observations_immutable ON price_observations;"
)

PRICE_OBSERVATION_IMMUTABLE_TRIGGER_SQL = """
CREATE TRIGGER trg_price_observations_immutable
BEFORE UPDATE OR DELETE ON price_observations
FOR EACH ROW
EXECUTE FUNCTION prevent_price_observations_mutation();
"""


class RetailerListing(Base):
    """External retailer product listing (Kapruka in current scope)."""

    __tablename__ = "retailer_listings"
    __table_args__ = (
        UniqueConstraint(
            "retailer_name",
            "external_product_id",
            name="uq_retailer_listings_retailer_external_id",
        ),
        CheckConstraint(
            "match_status IN ('matched_verified', 'candidate_review', 'unmatched', 'rejected')",
            name="ck_retailer_listings_match_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    retailer_name: Mapped[str] = mapped_column(
        String(50), nullable=False, default="kapruka", server_default=text("'kapruka'")
    )
    external_product_id: Mapped[str] = mapped_column(String(120), nullable=False)
    configuration_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_configurations.id", ondelete="SET NULL"),
        nullable=True,
    )
    match_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="candidate_review",
        server_default=text("'candidate_review'"),
    )
    listing_title: Mapped[str] = mapped_column(String(300), nullable=False)
    product_url: Mapped[str] = mapped_column(Text, nullable=False)
    vendor_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    island_wide_delivery: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    configuration: Mapped[ProductConfiguration | None] = relationship(
        back_populates="retailer_listings"
    )
    price_observations: Mapped[list[PriceObservation]] = relationship(
        back_populates="listing"
    )


class SyncLog(Base):
    """Audit record for a read-only external synchronization run."""

    __tablename__ = "sync_logs"
    __table_args__ = (
        CheckConstraint(
            "trigger_type IN ('manual', 'scheduled')",
            name="ck_sync_logs_trigger_type",
        ),
        CheckConstraint(
            "status IN ('running', 'success', 'partial_success', 'failed')",
            name="ck_sync_logs_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="kapruka_mcp",
        server_default=text("'kapruka_mcp'"),
    )
    trigger_type: Mapped[str] = mapped_column(String(30), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    finished_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    requests_made: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    listings_checked: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    observations_recorded: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    price_observations: Mapped[list[PriceObservation]] = relationship(
        back_populates="sync_log"
    )


class PriceObservation(Base):
    """Append-only historical snapshot of retailer price and availability."""

    __tablename__ = "price_observations"
    __table_args__ = (
        CheckConstraint(
            "availability_status IN ('in_stock', 'out_of_stock', 'unknown')",
            name="ck_price_observations_availability_status",
        ),
        Index(
            "ix_price_observations_listing_observed_at_desc",
            "listing_id",
            text("observed_at DESC"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("retailer_listings.id", ondelete="RESTRICT"),
        nullable=False,
    )
    sync_log_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sync_logs.id", ondelete="SET NULL"),
        nullable=True,
    )
    price_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    compare_at_price: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="LKR", server_default=text("'LKR'")
    )
    availability_status: Mapped[str] = mapped_column(String(20), nullable=False)
    stock_level: Mapped[str | None] = mapped_column(String(30), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    listing: Mapped[RetailerListing] = relationship(back_populates="price_observations")
    sync_log: Mapped[SyncLog | None] = relationship(back_populates="price_observations")


event.listen(
    PriceObservation.__table__,
    "after_create",
    DDL(PRICE_OBSERVATION_IMMUTABLE_FUNCTION_SQL),
)
event.listen(
    PriceObservation.__table__,
    "after_create",
    DDL(PRICE_OBSERVATION_DROP_TRIGGER_SQL),
)
event.listen(
    PriceObservation.__table__,
    "after_create",
    DDL(PRICE_OBSERVATION_IMMUTABLE_TRIGGER_SQL),
)
