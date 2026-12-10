"""Pydantic schemas for normalized read-only Kapruka MCP responses."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class NormalizedKaprukaListing(BaseModel):
    """Normalized product or variant listing returned by Kapruka MCP."""

    model_config = ConfigDict(extra="forbid")

    external_product_id: str = Field(..., min_length=1, max_length=120)
    parent_product_id: str = Field(..., min_length=1, max_length=80)
    variant_id: str | None = Field(default=None, max_length=80)
    listing_title: str = Field(..., min_length=1, max_length=300)
    product_url: str = Field(..., min_length=1)
    price_amount: Decimal | None = Field(default=None, ge=0)
    compare_at_price: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    availability_status: Literal["in_stock", "out_of_stock", "unknown"] = "unknown"
    stock_level: str | None = Field(default=None, max_length=30)
    image_url: str | None = None
    vendor_name: str | None = Field(default=None, max_length=120)
    island_wide_delivery: bool | None = None
    category_name: str | None = Field(default=None, max_length=120)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha():
            raise ValueError("Currency must be a 3-letter ISO code.")
        return cleaned

    @field_validator("product_url")
    @classmethod
    def validate_product_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("product_url must be an http/https URL.")
        return cleaned


class KaprukaSearchResult(BaseModel):
    """Normalized result page from kapruka_search_products."""

    model_config = ConfigDict(extra="forbid")

    items: list[NormalizedKaprukaListing]
    next_cursor: str | None = None
    total_estimate: int | None = None
