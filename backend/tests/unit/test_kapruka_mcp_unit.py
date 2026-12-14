"""Unit tests for Kapruka MCP normalization, allowlisting, caching, and error handling."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.integrations.kapruka_mcp.client import KaprukaMCPClient
from app.integrations.kapruka_mcp.exceptions import (
    KaprukaConnectionError,
    KaprukaRateLimitError,
    KaprukaResponseError,
    KaprukaTimeoutError,
    KaprukaToolNotAllowedError,
)
from app.integrations.kapruka_mcp.normalizer import (
    is_likely_laptop_candidate,
    normalize_product_detail,
    normalize_search_response,
)


def test_normalize_search_response_handles_valid_missing_and_unknown_fields() -> None:
    """Search normalization must preserve valid prices, unknown stock, and skip missing prices."""
    payload = {
        "results": [
            {
                "id": "LAP-1",
                "name": "Lenovo IdeaPad Laptop",
                "price": {"amount": 195000, "currency": "lkr"},
                "in_stock": True,
                "stock_level": "low",
                "category": {"name": "Electronics"},
                "url": "https://www.kapruka.com/buyonline/lap-1",
            },
            {
                "id": "LAP-2",
                "name": "HP ProBook Laptop",
                "price": None,
                "in_stock": None,
                "category": {"name": "Electronics"},
                "url": "https://www.kapruka.com/buyonline/lap-2",
            },
            {
                "id": "LAP-3",
                "name": "Acer Aspire Laptop",
                "price": {"amount": 0, "currency": "LKR"},
                "in_stock": False,
                "category": {"name": "Electronics"},
                "url": "https://www.kapruka.com/buyonline/lap-3",
            },
        ],
        "next_cursor": "abc123",
        "total_estimate": 3,
    }
    res = normalize_search_response(payload)
    assert len(res.items) == 3
    assert res.next_cursor == "abc123"
    assert res.total_estimate == 3

    assert res.items[0].price_amount == Decimal("195000.00")
    assert res.items[0].currency == "LKR"
    assert res.items[0].availability_status == "in_stock"

    # Missing price must stay None (never 0), missing in_stock must stay 'unknown'
    assert res.items[1].price_amount is None
    assert res.items[1].currency is None
    assert res.items[1].availability_status == "unknown"

    # Zero price is treated as unavailable (None)
    assert res.items[2].price_amount is None
    assert res.items[2].availability_status == "out_of_stock"


def test_normalize_search_response_rejects_malformed_payload() -> None:
    """Non-dict payloads or missing 'results' must raise KaprukaResponseError."""
    with pytest.raises(KaprukaResponseError):
        normalize_search_response(["not", "a", "dict"])
    with pytest.raises(KaprukaResponseError):
        normalize_search_response({"unexpected": []})


def test_normalize_product_detail_preserves_multiple_variants() -> None:
    """Multiple variants in kapruka_get_product must remain separate listings."""
    payload = {
        "id": "LAP-MULTI",
        "name": "Lenovo ThinkPad E14",
        "url": "https://www.kapruka.com/buyonline/lap-multi",
        "attributes": {"vendor": "Thinex"},
        "delivery": {"island_wide": True},
        "category": {"name": "ELECTRONICS"},
        "images": ["https://www.kapruka.com/img1.jpg"],
        "variants": [
            {
                "id": "var_8gb",
                "name": "8GB RAM",
                "sku": "TP-8G",
                "price": {"amount": 250000, "currency": "LKR"},
                "in_stock": True,
                "stock_level": "medium",
            },
            {
                "id": "var_16gb",
                "name": "16GB RAM",
                "sku": "TP-16G",
                "price": {"amount": 285000, "currency": "LKR"},
                "in_stock": False,
                "stock_level": "low",
            },
        ],
    }
    listings = normalize_product_detail(payload)
    assert len(listings) == 2
    assert listings[0].external_product_id == "LAP-MULTI::var_8gb"
    assert listings[0].price_amount == Decimal("250000.00")
    assert listings[0].availability_status == "in_stock"
    assert listings[1].external_product_id == "LAP-MULTI::var_16gb"
    assert listings[1].price_amount == Decimal("285000.00")
    assert listings[1].availability_status == "out_of_stock"


def test_is_likely_laptop_candidate_filters_accessories() -> None:
    """Accessory items like stands, bags, and skins must be filtered out."""
    assert is_likely_laptop_candidate("Asus Vivobook 15 Laptop", "Electronics") is True
    assert is_likely_laptop_candidate("UGREEN Foldable Laptop Stand", "Electronics") is False
    assert is_likely_laptop_candidate("15.6 inch Laptop Backpack", "Handbags And Travel Accessories") is False
    assert is_likely_laptop_candidate("5 In 1 Laptop Skin Pack", "Electronics") is False


@pytest.mark.asyncio
async def test_client_rejects_prohibited_tools() -> None:
    """Any tool outside the read-only allowlist must raise KaprukaToolNotAllowedError."""
    client = KaprukaMCPClient()
    for tool in ("kapruka_create_order", "kapruka_track_order", "unknown_write_tool"):
        with pytest.raises(KaprukaToolNotAllowedError):
            await client._invoke_tool(tool, {})


@pytest.mark.asyncio
async def test_client_handles_timeout_connection_and_rate_limit_errors() -> None:
    """Client must translate transport timeouts, HTTP errors, and 429s cleanly."""
    client = KaprukaMCPClient(timeout_seconds=1.0)

    with patch(
        "app.integrations.kapruka_mcp.client.streamable_http_client",
        side_effect=TimeoutError(),
    ):
        with pytest.raises(KaprukaTimeoutError):
            await client.search_products("laptop")

    with patch(
        "app.integrations.kapruka_mcp.client.streamable_http_client",
        side_effect=httpx.ConnectError("connection refused"),
    ):
        with pytest.raises(KaprukaConnectionError):
            await client.search_products("laptop")

    req = httpx.Request("POST", "https://mcp.kapruka.com/mcp")
    resp_429 = httpx.Response(429, request=req)
    with patch(
        "app.integrations.kapruka_mcp.client.streamable_http_client",
        side_effect=httpx.HTTPStatusError("rate limited", request=req, response=resp_429),
    ):
        with pytest.raises(KaprukaRateLimitError):
            await client.search_products("laptop")


@pytest.mark.asyncio
async def test_client_detail_cache_avoids_duplicate_calls() -> None:
    """get_product should reuse cached responses within TTL."""
    client = KaprukaMCPClient(detail_cache_ttl_seconds=600)
    sample_payload = {
        "id": "LAP-CACHED",
        "name": "Lenovo LOQ Laptop",
        "url": "https://www.kapruka.com/buyonline/lap-cached",
        "price": {"amount": 320000, "currency": "LKR"},
        "in_stock": True,
        "variants": [],
    }
    mock_invoke = AsyncMock(return_value=sample_payload)
    with patch.object(client, "_invoke_tool", mock_invoke):
        first = await client.get_product("LAP-CACHED", currency="LKR")
        second = await client.get_product("LAP-CACHED", currency="LKR")

    assert len(first) == 1
    assert first == second
    assert mock_invoke.await_count == 1


def test_compute_freshness_tier_boundaries_and_timezones() -> None:
    """Verify exact 24h and 30d boundaries and timezone-aware calculations."""
    from datetime import datetime, timedelta, timezone
    from app.services.listings import compute_freshness_tier

    fixed_now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)

    # 1. Within 24h -> fresh
    age, stale, tier = compute_freshness_tier(
        fixed_now - timedelta(hours=23, minutes=59), now=fixed_now
    )
    assert stale is False and tier == "fresh" and age < 24.0

    # 2. Exactly 24h boundary -> fresh
    age, stale, tier = compute_freshness_tier(
        fixed_now - timedelta(hours=24), now=fixed_now
    )
    assert age == 24.0 and stale is False and tier == "fresh"

    # 3. Older than 24h -> historical
    age, stale, tier = compute_freshness_tier(
        fixed_now - timedelta(hours=24, seconds=1), now=fixed_now
    )
    assert stale is True and tier == "historical"

    # 4. Exactly 30 days boundary -> historical
    age, stale, tier = compute_freshness_tier(
        fixed_now - timedelta(days=30), now=fixed_now
    )
    assert age == 720.0 and stale is True and tier == "historical"

    # 5. Older than 30 days -> older_historical
    age, stale, tier = compute_freshness_tier(
        fixed_now - timedelta(days=30, seconds=1), now=fixed_now
    )
    assert stale is True and tier == "older_historical"

    # 6. Non-UTC timezone-aware timestamp (+05:30) 2 hours before fixed_now
    lk_tz = timezone(timedelta(hours=5, minutes=30))
    obs_lk = (fixed_now - timedelta(hours=2)).astimezone(lk_tz)
    age, stale, tier = compute_freshness_tier(obs_lk, now=fixed_now)
    assert age == 2.0 and stale is False and tier == "fresh"
