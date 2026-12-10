"""Read-only Streamable HTTP client for the official Kapruka MCP server."""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.integrations.kapruka_mcp.exceptions import (
    KaprukaConnectionError,
    KaprukaRateLimitError,
    KaprukaResponseError,
    KaprukaTimeoutError,
    KaprukaToolNotAllowedError,
    KaprukaToolUnavailableError,
)
from app.integrations.kapruka_mcp.normalizer import (
    normalize_product_detail,
    normalize_search_response,
)
from app.integrations.kapruka_mcp.schemas import (
    KaprukaSearchResult,
    NormalizedKaprukaListing,
)

ALLOWED_READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "kapruka_list_categories",
        "kapruka_search_products",
        "kapruka_get_product",
        "kapruka_check_delivery",
    }
)


class _SlidingWindowRateLimiter:
    """Enforces a conservative requests-per-minute ceiling on client calls."""

    def __init__(self, max_per_minute: int) -> None:
        self._max_per_minute = max(1, max_per_minute)
        self._timestamps: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            while self._timestamps and now - self._timestamps[0] >= 60.0:
                self._timestamps.popleft()
            if len(self._timestamps) >= self._max_per_minute:
                wait_seconds = 60.0 - (now - self._timestamps[0])
                if wait_seconds > 0:
                    await asyncio.sleep(wait_seconds)
                now = time.monotonic()
                while self._timestamps and now - self._timestamps[0] >= 60.0:
                    self._timestamps.popleft()
            self._timestamps.append(time.monotonic())


class KaprukaMCPClient:
    """Bounded, read-only Streamable HTTP client for Kapruka MCP."""

    def __init__(
        self,
        endpoint: str = "https://mcp.kapruka.com/mcp",
        *,
        timeout_seconds: float = 20.0,
        max_requests_per_minute: int = 30,
        detail_cache_ttl_seconds: int = 1800,
    ) -> None:
        self._endpoint = endpoint
        self._timeout_seconds = timeout_seconds
        self._rate_limiter = _SlidingWindowRateLimiter(max_requests_per_minute)
        self._cache_ttl = detail_cache_ttl_seconds
        self._detail_cache: dict[tuple[str, str], tuple[float, list[NormalizedKaprukaListing]]] = {}
        self.requests_made: int = 0

    def _validate_tool_allowed(self, tool_name: str) -> None:
        if tool_name not in ALLOWED_READ_ONLY_TOOLS:
            raise KaprukaToolNotAllowedError(
                f"Tool '{tool_name}' is not in the read-only allowlist."
            )

    @staticmethod
    def _extract_json_payload(result: Any) -> Any:
        texts = [
            item.text
            for item in getattr(result, "content", [])
            if hasattr(item, "text") and isinstance(item.text, str)
        ]
        raw = "\n".join(texts).strip()
        if not raw:
            raise KaprukaResponseError("Empty response received from Kapruka MCP tool.")
        if getattr(result, "is_error", False) or raw.startswith("Error:"):
            lowered = raw.lower()
            if "rate limit" in lowered or "429" in lowered:
                raise KaprukaRateLimitError("Kapruka MCP rate limit exceeded.")
            raise KaprukaResponseError(raw[:300])
        if raw.startswith("No products found"):
            return {"results": [], "next_cursor": None, "total_estimate": 0}
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise KaprukaResponseError("Malformed JSON returned by Kapruka MCP tool.") from exc

    async def _invoke_tool(self, tool_name: str, params: dict[str, Any]) -> Any:
        self._validate_tool_allowed(tool_name)
        await self._rate_limiter.acquire()

        async def _execute() -> Any:
            async with streamable_http_client(self._endpoint) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    tools_result = await session.list_tools()
                    advertised = {t.name for t in tools_result.tools}
                    if tool_name not in advertised:
                        raise KaprukaToolUnavailableError(
                            f"Allowlisted tool '{tool_name}' is not advertised by server."
                        )
                    return await session.call_tool(tool_name, {"params": params})

        try:
            self.requests_made += 1
            raw_result = await asyncio.wait_for(_execute(), timeout=self._timeout_seconds)
        except (KaprukaToolNotAllowedError, KaprukaToolUnavailableError):
            raise
        except TimeoutError as exc:
            raise KaprukaTimeoutError(
                f"Kapruka MCP call '{tool_name}' timed out after {self._timeout_seconds}s."
            ) from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                raise KaprukaRateLimitError("Kapruka MCP returned HTTP 429 rate limit.") from exc
            raise KaprukaConnectionError(
                f"Kapruka MCP HTTP error {exc.response.status_code}."
            ) from exc
        except (httpx.HTTPError, OSError) as exc:
            raise KaprukaConnectionError("Failed to reach Kapruka MCP endpoint.") from exc

        return self._extract_json_payload(raw_result)

    async def list_categories(self, *, depth: int = 2) -> dict[str, Any]:
        payload = await self._invoke_tool(
            "kapruka_list_categories",
            {"depth": depth, "response_format": "json"},
        )
        if not isinstance(payload, dict):
            raise KaprukaResponseError("Invalid category response format.")
        return payload

    async def search_products(
        self,
        query: str,
        *,
        limit: int = 20,
        cursor: str | None = None,
        currency: str = "LKR",
        in_stock_only: bool = False,
        category: str | None = None,
    ) -> KaprukaSearchResult:
        params: dict[str, Any] = {
            "q": query,
            "limit": limit,
            "currency": currency,
            "in_stock_only": in_stock_only,
            "response_format": "json",
        }
        if cursor is not None:
            params["cursor"] = cursor
        if category is not None:
            params["category"] = category

        payload = await self._invoke_tool("kapruka_search_products", params)
        return normalize_search_response(payload)

    async def get_product(
        self,
        product_id: str,
        *,
        currency: str = "LKR",
        use_cache: bool = True,
    ) -> list[NormalizedKaprukaListing]:
        cache_key = (product_id, currency.upper())
        if use_cache and self._cache_ttl > 0:
            cached = self._detail_cache.get(cache_key)
            if cached is not None:
                expires_at, listings = cached
                if time.monotonic() < expires_at:
                    return listings

        payload = await self._invoke_tool(
            "kapruka_get_product",
            {
                "product_id": product_id,
                "currency": currency.upper(),
                "response_format": "json",
            },
        )
        listings = normalize_product_detail(payload)
        if self._cache_ttl > 0:
            self._detail_cache[cache_key] = (
                time.monotonic() + self._cache_ttl,
                listings,
            )
        return listings

    async def check_delivery(
        self,
        city: str,
        *,
        product_id: str | None = None,
        currency: str = "LKR",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "city": city,
            "currency": currency,
            "response_format": "json",
        }
        if product_id is not None:
            params["product_id"] = product_id
        payload = await self._invoke_tool("kapruka_check_delivery", params)
        if not isinstance(payload, dict):
            raise KaprukaResponseError("Invalid delivery check response format.")
        return payload
