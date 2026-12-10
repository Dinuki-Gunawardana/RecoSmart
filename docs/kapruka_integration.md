# RecoSmart — Stage 4: Read-Only Kapruka MCP Integration Guide

## 1. Integration Architecture
The Kapruka integration is implemented as a strictly **read-only** Streamable HTTP MCP adapter under `backend/app/integrations/kapruka_mcp/`, coordinated with PostgreSQL via `RetailerRepository` and `services/`:

- `backend/app/integrations/kapruka_mcp/client.py` — `KaprukaMCPClient` using the official Python `mcp` SDK (`streamable_http_client` + `ClientSession`), sliding-window rate limiter, TTL detail cache, and explicit tool allowlisting.
- `backend/app/integrations/kapruka_mcp/normalizer.py` — Defensive parsing of `kapruka_search_products` and `kapruka_get_product`, variant preservation (`{product_id}::{variant_id}` when multiple variants exist), `unknown` stock handling, and accessory filtering.
- `backend/app/repositories/retailer.py` — Async SQLAlchemy persistence for `retailer_listings`, append-only `price_observations`, `sync_logs`, and `admin_audit_logs`.
- `backend/app/services/kapruka_sync.py` — Overlap-safe (`asyncio.Lock` + DB `running` check) and transaction-safe sync orchestration.
- `backend/app/services/listings.py` — Controlled manual matching workflow and observation freshness (`age_hours`, `is_stale`) computation.

---

## 2. Approved vs. Prohibited MCP Tools
- **Approved Read-Only Tools (`ALLOWED_READ_ONLY_TOOLS`):**
  - `kapruka_list_categories`
  - `kapruka_search_products`
  - `kapruka_get_product`
  - `kapruka_check_delivery`
- **Prohibited Operations:** `kapruka_create_order`, `kapruka_track_order`, checkout, payment, delivery booking, customer PII operations, or any non-allowlisted tool are rejected at the client boundary with `KaprukaToolNotAllowedError`. No web scraping or automated fetching of `product_url` is performed.

---

## 3. Configuration Settings (`backend/.env.example`)
- `KAPRUKA_MCP_ENDPOINT` (default: `https://mcp.kapruka.com/mcp`)
- `KAPRUKA_MCP_TIMEOUT_SECONDS` (default: `20.0`, range `1.0–120.0`)
- `KAPRUKA_MCP_MAX_REQUESTS_PER_MINUTE` (default: `30`, range `1–60`)
- `KAPRUKA_FRESHNESS_THRESHOLD_HOURS` (default: `24`)
- `KAPRUKA_DETAIL_CACHE_TTL_SECONDS` (default: `1800`, matching Kapruka's 30-minute server cache)

---

## 4. Running & Using the Backend Locally

### Start the API Server
```powershell
cd E:\RecoSmart\backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

### Trigger a Read-Only Kapruka Sync
```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/admin/sync/kapruka" `
  -ContentType "application/json" `
  -Body '{"queries": ["laptop"], "limit_per_query": 20, "refresh_matched": true}'
```

### Review Candidate Listings & Manually Match
1. Retrieve candidates awaiting review:
   `GET /api/v1/admin/listings/review?match_status=candidate_review`
2. Explicitly approve a match to a verified or partial `ProductConfiguration`:
   `POST /api/v1/admin/listings/{listing_id}/match` with:
   ```json
   {
     "match_status": "matched_verified",
     "configuration_id": "<product_configuration_uuid>",
     "actor": "local_admin",
     "notes": "Verified exact SKU match"
   }
   ```
   *(Every match action is recorded in `admin_audit_logs`, and subsequent syncs preserve `matched_verified` matches.)*

### Query Listings, Offers & Price History
- `GET /api/v1/listings`
- `GET /api/v1/listings/{listing_id}`
- `GET /api/v1/listings/{listing_id}/price-history?days=30`
- `GET /api/v1/products/{config_id}/offers`

---

## 5. Rate Limits, Freshness & Security Limitations
- **Rate Limits & Caching:** Kapruka enforces 60 req/min per IP and caches product reads up to 30 minutes. `KaprukaMCPClient` defaults to max 30 req/min and caches `get_product` responses for 30 minutes (`1800s`) without background polling.
- **Freshness:** Kapruka MCP does not expose a per-record `updated_at` timestamp. `observed_at` records when RecoSmart observed the response (not the retailer's last edit time), and offers older than `KAPRUKA_FRESHNESS_THRESHOLD_HOURS` are flagged `is_stale: true`.
- **Admin Endpoint Security Limitation:** Authentication/authorization is **not yet implemented** on `/api/v1/admin/*` endpoints in this local-development stage. Do **not** expose admin endpoints publicly without adding authentication or network access controls.

---

## 6. Running Tests
```powershell
cd E:\RecoSmart\backend
.\.venv\Scripts\pytest.exe -v
```
*(All unit and integration tests use mocked Kapruka MCP responses and do not require live internet access.)*
