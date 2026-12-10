"""Defensive parsing and normalization of Kapruka MCP tool payloads."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from app.integrations.kapruka_mcp.exceptions import KaprukaResponseError
from app.integrations.kapruka_mcp.schemas import (
    KaprukaSearchResult,
    NormalizedKaprukaListing,
)

_ACCESSORY_KEYWORDS = (
    "stand",
    "bag",
    "backpack",
    "sleeve",
    "skin",
    "sticker",
    "charger",
    "adapter",
    "bracket",
    "riser",
    "cooler",
    "cooling pad",
    "keyboard cover",
    "screen protector",
)


def is_likely_laptop_candidate(title: str, category_name: str | None = None) -> bool:
    """Heuristic filter to exclude obvious non-laptop accessories during discovery."""
    lowered = title.lower()
    if any(kw in lowered for kw in _ACCESSORY_KEYWORDS):
        return False
    if category_name and category_name.lower() in {
        "handbags and travel accessories",
        "fashion accessories",
        "greeting cards",
        "grocery items",
        "restaurant food",
    }:
        return False
    return "laptop" in lowered or "notebook" in lowered or "macbook" in lowered


def _parse_availability(raw_in_stock: Any) -> Literal["in_stock", "out_of_stock", "unknown"]:
    if raw_in_stock is True:
        return "in_stock"
    if raw_in_stock is False:
        return "out_of_stock"
    return "unknown"


def _parse_price_block(
    price_obj: Any,
) -> tuple[Decimal | None, str | None]:
    if not isinstance(price_obj, dict):
        return None, None
    raw_amount = price_obj.get("amount")
    raw_currency = price_obj.get("currency")
    if raw_amount is None or isinstance(raw_amount, bool):
        return None, None
    try:
        amount = Decimal(str(raw_amount)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None, None
    if amount <= 0:
        return None, None
    currency = (
        str(raw_currency).strip().upper()
        if isinstance(raw_currency, str) and len(raw_currency.strip()) == 3
        else None
    )
    if currency is None:
        return None, None
    return amount, currency


def normalize_search_response(payload: Any) -> KaprukaSearchResult:
    """Normalize raw JSON output from kapruka_search_products."""
    if not isinstance(payload, dict):
        raise KaprukaResponseError("Search payload must be a JSON object.")

    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise KaprukaResponseError("Search payload missing 'results' list.")

    items: list[NormalizedKaprukaListing] = []
    for row in raw_results:
        if not isinstance(row, dict):
            continue
        pid = row.get("id")
        name = row.get("name")
        url = row.get("url")
        if not (isinstance(pid, str) and pid.strip() and isinstance(name, str) and name.strip() and isinstance(url, str) and url.strip().startswith(("http://", "https://"))):
            continue

        price_amount, currency = _parse_price_block(row.get("price"))
        compare_amount, _ = _parse_price_block(row.get("compare_at_price"))
        category = row.get("category") if isinstance(row.get("category"), dict) else {}
        stock_level = (
            str(row["stock_level"])[:30]
            if isinstance(row.get("stock_level"), str) and row["stock_level"].strip()
            else None
        )
        items.append(
            NormalizedKaprukaListing(
                external_product_id=pid.strip(),
                parent_product_id=pid.strip(),
                variant_id=None,
                listing_title=name.strip()[:300],
                product_url=url.strip(),
                price_amount=price_amount,
                compare_at_price=compare_amount,
                currency=currency,
                availability_status=_parse_availability(row.get("in_stock")),
                stock_level=stock_level,
                image_url=row.get("image_url") if isinstance(row.get("image_url"), str) else None,
                vendor_name=None,
                island_wide_delivery=None,
                category_name=category.get("name") if isinstance(category.get("name"), str) else None,
                raw_metadata={
                    "source_tool": "kapruka_search_products",
                    "category": category,
                },
            )
        )

    next_cursor = payload.get("next_cursor")
    total_est = payload.get("total_estimate")
    return KaprukaSearchResult(
        items=items,
        next_cursor=next_cursor if isinstance(next_cursor, str) else None,
        total_estimate=total_est if isinstance(total_est, int) else None,
    )


def normalize_product_detail(payload: Any) -> list[NormalizedKaprukaListing]:
    """Normalize raw JSON output from kapruka_get_product, preserving distinct variants."""
    if not isinstance(payload, dict):
        raise KaprukaResponseError("Product detail payload must be a JSON object.")

    pid = payload.get("id")
    name = payload.get("name")
    url = payload.get("url")
    if not (isinstance(pid, str) and pid.strip() and isinstance(name, str) and name.strip() and isinstance(url, str) and url.strip().startswith(("http://", "https://"))):
        raise KaprukaResponseError("Product detail payload missing required id, name, or valid url.")

    pid = pid.strip()
    base_name = name.strip()
    url = url.strip()

    attrs = payload.get("attributes") if isinstance(payload.get("attributes"), dict) else {}
    vendor = attrs.get("vendor") if isinstance(attrs.get("vendor"), str) else None
    delivery = payload.get("delivery") if isinstance(payload.get("delivery"), dict) else {}
    island_wide = delivery.get("island_wide") if isinstance(delivery.get("island_wide"), bool) else None
    category = payload.get("category") if isinstance(payload.get("category"), dict) else {}
    category_name = category.get("name") if isinstance(category.get("name"), str) else None
    images = payload.get("images") if isinstance(payload.get("images"), list) else []
    first_image = images[0] if images and isinstance(images[0], str) else None

    raw_variants = payload.get("variants") if isinstance(payload.get("variants"), list) else []
    valid_variants = [v for v in raw_variants if isinstance(v, dict) and isinstance(v.get("id"), str) and v["id"].strip()]

    # If multiple distinct variants exist, emit one listing per variant without merging.
    if len(valid_variants) > 1:
        listings: list[NormalizedKaprukaListing] = []
        for var in valid_variants:
            vid = var["id"].strip()
            vname = var.get("name") if isinstance(var.get("name"), str) else vid
            title = f"{base_name} — {vname.strip()}"[:300]
            price_amount, currency = _parse_price_block(var.get("price"))
            compare_amount, _ = _parse_price_block(var.get("compare_at_price"))
            stock_level = (
                str(var["stock_level"])[:30]
                if isinstance(var.get("stock_level"), str) and var["stock_level"].strip()
                else None
            )
            listings.append(
                NormalizedKaprukaListing(
                    external_product_id=f"{pid}::{vid}"[:120],
                    parent_product_id=pid,
                    variant_id=vid,
                    listing_title=title,
                    product_url=url,
                    price_amount=price_amount,
                    compare_at_price=compare_amount,
                    currency=currency,
                    availability_status=_parse_availability(var.get("in_stock")),
                    stock_level=stock_level,
                    image_url=first_image,
                    vendor_name=vendor,
                    island_wide_delivery=island_wide,
                    category_name=category_name,
                    raw_metadata={
                        "source_tool": "kapruka_get_product",
                        "variant_sku": var.get("sku"),
                    },
                )
            )
        return listings

    price_amount, currency = _parse_price_block(payload.get("price"))
    compare_amount, _ = _parse_price_block(payload.get("compare_at_price"))
    stock_level = (
        str(payload["stock_level"])[:30]
        if isinstance(payload.get("stock_level"), str) and payload["stock_level"].strip()
        else None
    )
    single_vid = valid_variants[0]["id"].strip() if len(valid_variants) == 1 else None
    return [
        NormalizedKaprukaListing(
            external_product_id=pid,
            parent_product_id=pid,
            variant_id=single_vid,
            listing_title=base_name[:300],
            product_url=url,
            price_amount=price_amount,
            compare_at_price=compare_amount,
            currency=currency,
            availability_status=_parse_availability(payload.get("in_stock")),
            stock_level=stock_level,
            image_url=first_image,
            vendor_name=vendor,
            island_wide_delivery=island_wide,
            category_name=category_name,
            raw_metadata={"source_tool": "kapruka_get_product"},
        )
    ]
