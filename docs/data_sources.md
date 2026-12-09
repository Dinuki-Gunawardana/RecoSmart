# RecoSmart — Data-Source Feasibility Investigation: Kapruka MCP

## 1. Investigation Date
- **Date:** 2026-12-09 (Asia/Colombo, UTC+05:30)
- **Phase:** Phase 1, Task 1 — Research and Data-Source Feasibility

---

## 2. Official Documentation References
- **Documentation Portal:** `https://mcp.kapruka.com/` (HTTP `200 OK`, served via Cloudflare / Caddy)
- **MCP Endpoint:** `https://mcp.kapruka.com/mcp`
- **Health Endpoint:** `https://mcp.kapruka.com/health` (`{"status":"ok"}`)
- **UCP Discovery / Endpoints (documented on portal, not tested):**
  - `kapruka.com/.well-known/ucp`
  - `https://mcp.kapruka.com/ucp/v1` (REST) and `https://mcp.kapruka.com/ucp/mcp` (MCP)
- **Contact for Partnerships / Higher Limits (documented on portal):** `hello@kapruka.com` (Built by Kapruka Techroot Pvt Ltd)

---

## 3. Connection Method
- **Transport:** Streamable HTTP (`https://mcp.kapruka.com/mcp`), no authentication required on the public tier.
- **Client SDK Used:** Official Python `mcp` SDK (`mcp==2.3.0`) in an isolated temporary virtual environment (`mcp.client.streamable_http.streamable_http_client` + `mcp.ClientSession`).
- **Observed Protocol & Server Metadata (`session.initialize()`):**
  - **Protocol Version:** `2025-11-25`
  - **Server Name:** `kapruka_mcp`
  - **Server Version:** `1.30.0`
  - **Capabilities:** `tools` (`list_changed: false`), `prompts` (`list_changed: false`, 0 prompts), `resources` (`subscribe: false`, `list_changed: false`, 0 resources), `experimental: {}`.
  - **Note on Tool Payload Shape:** Every tool expects its arguments nested under a top-level `"params"` object (e.g., `{"params": {"q": "laptop", "response_format": "json"}}`).

---

## 4. Actual Tools and Input Schemas

While the documentation page text mentions *"Seven tools"* in one heading and displays 9 tool cards, the live MCP server exposes **10 tools** via `list_tools()`:

| Tool Name | Read-Only Hint | Tested in Investigation | Input Schema (`params`) |
| :--- | :---: | :---: | :--- |
| `kapruka_list_categories` | `true` | Yes | `depth` (`int`, 1–2, default `1`), `response_format` (`'markdown'` \| `'json'`) |
| `kapruka_search_products` | `true` | Yes | `q` (`str`, min 3 chars, **required**), `category` (`str \| null`), `limit` (`int`, 1–50, default `10`), `cursor` (`str \| null`), `currency` (`str`, default `'LKR'`; `LKR`, `USD`, `GBP`, `AUD`, `EUR`), `min_price` (`number \| null`), `max_price` (`number \| null`), `in_stock_only` (`bool`, default `false`), `sort` (`'relevance'` \| `'price_asc'` \| `'price_desc'` \| `'newest'` \| `'bestseller'`), `include_stubs` (`bool`, deprecated), `response_format` (`'markdown'` \| `'json'`) |
| `kapruka_get_product` | `true` | Yes | `product_id` (`str`, 3–80 chars, **required**), `currency` (`str`, default `'LKR'`), `type` (`str \| null`), `response_format` (`'markdown'` \| `'json'`) |
| `kapruka_list_delivery_cities` | `true` | No | `query` (`str \| null`), `limit` (`int`, 1–50, default `25`), `response_format` |
| `kapruka_check_delivery` | `true` | No | `city` (`str \| null`), `zone` (`str \| null`), `delivery_date` (`str \| null`), `product_id` (`str \| null`), `currency` (`str \| null`), `cart` (`list \| null`), `other_items_total` (`number \| null`), `gift_message` (`str \| null`), `response_format` |
| `kapruka_render_options_card` | `true` | No | `items` (`list[{product_id, ref}]`, 1–4, **required**), `currency` (`str`, default `'LKR'`), `courtesy` (`{currency, per_usd} \| null`), `footer_note` (`str \| null`) |
| `kapruka_gift_countries` | `true` | No | `currency` (`str`, default `'LKR'`), `response_format` |
| `kapruka_gift_country_products` | `true` | No | `country` (`str`, **required**), `type` (`str \| null`), `currency` (`str`, default `'LKR'`), `response_format` |
| `kapruka_track_order` | `true` | No | `order_number` (`str`, 4–40 chars, **required**), `response_format` |
| `kapruka_create_order` | `false` | **Never Called** | `cart`, `recipient`, `delivery`, `sender`, `gift_message`, `currency`, `response_format` |

---

## 5. Sample Product-Search Results

Searches were executed with `limit=20`, `response_format="json"`, `currency="LKR"`:

| Query | Returned | `total_estimate` | Top Category Facets Observed |
| :--- | :---: | :---: | :--- |
| `laptop` | 20 | 119 | `Electronics` (59), `Computers And Accessories` (40), `Fashion Accessories` (27), `Handbags And Travel Accessories` (26) |
| `desktop` | 20 | 209 | `Electronics` (133), `Computers And Accessories` (75), `Home And Lifestyle` (41) |
| `monitor` | 20 | 175 | `Electronics` (115), `Audio And Home Entertainment` (41), `Wearable Technology` (22), `Pharmacy` (20) |
| `SSD` | 20 | 49 | `Electronics` (35), `Computers And Accessories` (23), `Storage And Memory` (8), `Storage Solutions` (6) |
| `RAM` | 20 | 236 | `Grocery Items` (85), `Electronics` (58), `Restaurant Food` (47), `Snacks And Sweets` (21) |
| `keyboard` | 20 | 89 | `Electronics` (60), `Computers And Accessories` (54), `Kids Toys` (6) |
| `mouse` | 20 | 120 | `Electronics` (64), `Computers And Accessories` (61), `Greeting Cards` (17) |
| `router` | 15 | 15 | `Electronics` (15), `Computers And Accessories` (11), `Cables And Connecters` (4) |

### Trimmed Sample Search Item (`q="laptop"`)
```json
{
  "id": "EF_PC_ELEC0V701POD00552",
  "type": "product",
  "name": "Asus Vivobook I3 13th Gen Laptop",
  "price": { "amount": 195000, "currency": "LKR" },
  "compare_at_price": null,
  "in_stock": true,
  "stock_level": "low",
  "category": { "id": "cat_general", "name": "General", "slug": "general" },
  "url": "https://www.kapruka.com/buyonline/asus-vivobook-i3-13th-gen-lapt/kid/ef_pc_elec0v701pod00552"
}
```
*(Observation: In `q="laptop"`, the top 20 results contained ~10 actual laptops—such as Asus Vivobook, Lenovo Ideapad 3/5, and Bmax Maxbook models—mixed with laptop stands, skins, and brackets.)*

---

## 6. Sample Detailed Product Response (`kapruka_get_product`)

Trimmed response for `product_id="EF_PC_ELEC0V701POD00552"` (`currency="LKR"`, `response_format="json"`):

```json
{
  "id": "EF_PC_ELEC0V701POD00552",
  "name": "Asus Vivobook I3 13th Gen Laptop",
  "description": "The Asus Vivobook I3 13th Gen Laptop (F1504V) is built for everyday computing, from work and study to browsing and streaming. This silver 15.6-inch Vivobook pairs an Intel Core i3 13th Gen processor with fast storage for smooth, reliable performance...",
  "description_format": "text",
  "price": { "amount": 195000, "currency": "LKR" },
  "compare_at_price": null,
  "in_stock": true,
  "stock_level": "low",
  "category": {
    "id": "cat_electronics",
    "name": "ELECTRONICS",
    "slug": "electronics",
    "path": "electronics"
  },
  "variants": [
    {
      "id": "EF_PC_ELEC0V701POD00552_default",
      "name": "Default",
      "sku": "EF_PC_ELEC0V701POD00552",
      "price": { "amount": 195000, "currency": "LKR" },
      "compare_at_price": null,
      "in_stock": true,
      "stock_level": "low",
      "attributes": { "weight": "0" }
    }
  ],
  "images": ["<3 image URLs>"],
  "attributes": {
    "type": "ELECTRONICS",
    "subtype": "ELECTRONICS",
    "weight": "0",
    "vendor": "Thinex"
  },
  "shipping": {
    "ships_from": "LK",
    "ships_internationally": false,
    "restricted_countries": []
  },
  "delivery": { "island_wide": true },
  "rating": null,
  "url": "https://www.kapruka.com/buyonline/asus-vivobook-i3-13th-gen-lapt/kid/ef_pc_elec0v701pod00552"
}
```

Additional detailed products retrieved and verified:
- `EF_PC_ELEC0V701POD00984` — *Bestoss 128gb Nvme Ssd* (`LKR 8,200`, `in_stock: true`, `vendor: "Thinex"`)
- `EF_PC_ELEC0V701POD01033` — *Meetion M100 Wired Mouse* (`LKR 1,750`, `in_stock: true`, `vendor: "Thinex"`)

---

## 7. Product Category Coverage
- `kapruka_list_categories(depth=2)` returned **65** top-level navigation categories (including gifts, cakes, flowers, groceries, liquor, pharmacy, and `Electronic`).
- Under `Electronic`, **20** sub-categories were returned:
  - Computing-relevant: `Computers And Accessories`, `Storage And Memory`, `Networking Devices`, `Cables And Connecters`, `Gaming`, `Tablets And Accessories`, `Audio And Home Entertainment`, `Batteries And Chargers`, `Accessories and Gadgets`.
  - Non-computing under `Electronic`: `Home Appliances`, `Kitchen Appliances`, `Personal Care`, `Tools and Machinery`, `Light and Power`.
- **Vocabulary mismatch (documented and observed):** Navigation category names from `kapruka_list_categories` (e.g., `"Electronic"`) differ from search facet names in `kapruka_search_products` (e.g., `"Electronics"`, `"Computers And Accessories"`, `"Storage Solutions"`). Invalid `category` values are silently dropped by `kapruka_search_products` and replaced with `valid_categories`.

---

## 8. Available Data Fields

### Search Result Fields (`kapruka_search_products`)
- `id`, `type`, `name`, `summary`, `price` (`amount`, `currency`), `compare_at_price`, `in_stock`, `stock_level`, `image_url`, `category` (`id`, `name`, `slug`), `rating` (`null`), `ships_internationally`, `url`.
- Envelope fields: `results`, `next_cursor`, `total_estimate`, `applied_filters`, `facets.categories`.

### Product Detail Fields (`kapruka_get_product`)
- All search-level fields plus: `description`, `description_format`, `economy_delivery`, `category.path`, `variants` (`id`, `name`, `sku`, `price`, `compare_at_price`, `in_stock`, `stock_level`, `attributes`), `images` (list of URLs), `attributes` (`type`, `subtype`, `weight`, `vendor`), `shipping` (`ships_from`, `ships_internationally`, `restricted_countries`), `delivery` (`island_wide`, optional `deliverable_city_count`, `deliverable_cities`), `international_gift`.

### Missing Fields Important for RecoSmart
- **No structured hardware specification fields:** CPU model/generation, RAM size/type, storage capacity/interface, GPU, display size/resolution/refresh rate, battery capacity, weight (observed as `"0"`), warranty, or OS are **not** structured fields; they only appear inconsistently inside `name`, `summary`, and `description`.
- **No per-record freshness timestamp:** Responses do not include a `last_updated` or `verified_at` timestamp on product records.
- **No user ratings/reviews:** `rating` was `null` on all tested items.

---

## 9. Pagination and Filtering Behaviour
- **Pagination:** Cursor-based (`cursor` -> `next_cursor`), `limit` 1–50 (default 10).
- **Verified 3-Page Cap:** Testing `q="laptop"` with `limit=5` (`total_estimate=119`) returned:
  - Page 1: 5 items + `next_cursor` (`eyJ1IjoiTlE9PSIsInAiOjJ9`)
  - Page 2: 5 items + `next_cursor` (`eyJ1IjoiTVRBPSIsInAiOjN9`)
  - Page 3: 5 items + `next_cursor: null`
  - Maximum reachable results per query is capped at 3 pages (at most `3 × 50 = 150` items). The server docs explicitly state this cap is *"to discourage catalog enumeration"*.
- **Keyword Matching Behaviour:** Search matches **any** query word / broad token, producing noisy results for short or ambiguous hardware terms (e.g., `"RAM"` matched groceries/restaurant food).
- **Filtering & Sorting Test:** `q="laptop"`, `in_stock_only=True`, `min_price=50000`, `max_price=500000`, `sort="price_asc"`, `limit=10` returned **7** laptops sorted ascending from `LKR 154,800` to `LKR 365,300` (`total_estimate=7`). *(Note: Some laptops seen in the unfiltered `q="laptop"` top 20—such as `Bmax Maxbook X17 Pro` at `LKR 286,000`—did not appear in this filtered 7-item set; the exact server-side filtering rule behind this discrepancy is unknown.)*

---

## 10. Rate Limits and Caching
- **Rate Limits (verified in HTTP headers & docs):**
  - `60 requests / minute` per client IP across all tools (HTTP headers observed on `https://mcp.kapruka.com/`: `ratelimit-limit: 60`, `ratelimit-remaining: 59`, `ratelimit-reset: 60`).
  - `30 kapruka_create_order calls / hour` per client IP.
- **Caching (documented in server instructions & docs):**
  - Server-side cache of **up to 30 minutes** for product and category reads.
  - Write endpoints are never cached.
  - Cloudflare header observed on docs page: `cf-cache-status: DYNAMIC`.

---

## 11. Limitations and Data-Reuse Considerations

### Verified Limitations
1. **Shallow Laptop Catalog:** Kapruka is a general e-commerce/gifting platform, not a specialist computer hardware retailer. Only ~10 actual laptops were observed in the top results for `"laptop"`, alongside accessories/stands.
2. **Unstructured Hardware Specs:** No structured CPU/RAM/GPU/display/warranty fields; extracting specs from descriptions is error-prone and incomplete (e.g., some listings omit RAM or storage details).
3. **Noisy Search Relevance:** Broad word matching causes off-domain hits (e.g., `"RAM"` -> groceries; `"monitor"` -> audio/pharmacy).
4. **3-Page Pagination Cap:** Prevents full catalog indexing/syncing via MCP search.
5. **No Product-Level Freshness Timestamp:** Only a 30-minute server cache is stated; no `updated_at` field is returned.

### Data-Reuse & Governance Considerations
- Public, unauthenticated access to `https://mcp.kapruka.com/mcp` **does not** grant unrestricted bulk data-reuse, redistribution, or offline mirroring rights.
- The 3-page pagination cap explicitly discourages catalog enumeration.
- Storing live prices/stock offline beyond short-term caching risks staleness, and Kapruka's commercial/partnership terms (`hello@kapruka.com`) would need review before any production redistribution.

---

## 12. Suitability Assessment for RecoSmart

- **As a Primary Data Source:** **Not suitable.** The laptop/PC hardware selection is too small, lacks structured hardware specifications required for reliable SQL filtering and side-by-side comparisons, and cannot be cleanly enumerated into PostgreSQL + `pgvector` due to the 3-page cap and lack of explicit bulk-reuse terms.
- **As a Secondary / Live-Tool Complement:** **Potentially useful** as a supplementary live-lookup tool (e.g., checking whether a specific accessory or laptop is available on Kapruka with island-wide Sri Lankan delivery) *if* usage stays within public-tier terms or an approved partnership is arranged.
- **Verified vs. Unanswered Questions:**
  - *Verified:* Transport, protocol (`2025-11-25`), 10 live tools, schemas, category tree, search/filter/pagination behavior, returned product fields, and rate-limit headers.
  - *Unanswered:* Whether Kapruka offers an authorised bulk product feed (CSV/JSON/API) for partners via `hello@kapruka.com`, and why the filtered `laptop` query returned 7 items instead of including all `in_stock` laptops between 50k–500k LKR.
