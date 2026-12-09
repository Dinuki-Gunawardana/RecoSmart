# RecoSmart — Backend Architecture and Database Design

> **Document Status:** Phase 2 Architecture & Database Design (Design Only — Not Yet Implemented)  
> **Target Scope:** Initial catalogue of approximately **10–15 carefully verified exact laptop configurations** relevant to Sri Lanka, designed to scale cleanly without unnecessary enterprise complexity.  
> **Core Stack:** Python, FastAPI, Pydantic, PostgreSQL + `pgvector`, SQLAlchemy, Alembic, `pytest`, with future LangChain, LangGraph, and local Sentence Transformers (`all-MiniLM-L6-v2`) integration.

---

## 1. Backend Architecture

RecoSmart follows a **modular layered monolith** in Python + FastAPI. This keeps local development simple and free while preserving clean separation of concerns between HTTP transport, domain/validation logic, persistence, external MCP integration, and future agentic AI orchestration.

### 1.1 Proposed Directory Structure

```text
backend/
├── app/
│   ├── main.py                     # FastAPI app factory, lifespan, router registration
│   ├── core/
│   │   ├── config.py               # Pydantic Settings (.env loading, DB URL, MCP config)
│   │   └── logging.py              # Structured application logging
│   ├── db/
│   │   ├── base.py                 # SQLAlchemy 2.x DeclarativeBase & common mixins
│   │   ├── session.py              # Async SQLAlchemy 2.x engine (asyncpg) & AsyncSession dependency
│   │   └── migrations/             # Alembic migrations (including pgvector extension)
│   ├── models/                     # SQLAlchemy ORM models
│   ├── schemas/                    # Pydantic v2 request/response & validation schemas
│   ├── repositories/               # Data-access layer (SQL & pgvector queries)
│   ├── services/                   # Business logic (discovery, comparison, provenance, sync)
│   ├── integrations/
│   │   └── kapruka_mcp/            # Read-only Kapruka MCP client & response normalizer
│   ├── rag/                        # Future: Sentence Transformers & hybrid retriever
│   ├── agent/                      # Future: LangChain tools & LangGraph workflow
│   └── api/
│       └── v1/
│           ├── router.py           # /api/v1 router aggregation
│           ├── health.py           # Health & DB readiness checks
│           ├── products.py         # Discovery, details, comparison, provenance
│           ├── offers.py           # Kapruka retailer offers & price history
│           └── admin.py            # Verification, matching & sync triggers
├── tests/
│   ├── unit/
│   ├── integration/
│   └── db/
├── alembic.ini
└── pyproject.toml
```

### 1.2 Layer Responsibilities & Communication Flow

1. **API Layer (`api/v1/` + `schemas/`):**
   - Exposes async REST endpoints via FastAPI.
   - Validates query parameters and request payloads with Pydantic v2.
   - Injects an `AsyncSession` via `async def get_db() -> AsyncGenerator[AsyncSession, None]`, delegates work to `services/`, and serializes typed responses. Never contains raw SQL.
2. **Service Layer (`services/`):**
   - Orchestrates domain rules asynchronously: structured filtering, side-by-side comparison trade-offs, provenance checks, staleness labeling, and Kapruka MCP sync coordination.
   - Coordinates between `repositories/` and `integrations/kapruka_mcp/`.
   - Exposes clean async Python service methods that **both** REST endpoints and future **LangChain/LangGraph tools** will call, ensuring consistent grounding and provenance rules across UI filters and conversational AI.
3. **Repository Layer (`repositories/`):**
   - Uses **SQLAlchemy 2.x asynchronous engine (`create_async_engine`) and `AsyncSession` (`async_sessionmaker`)** backed by the **`asyncpg`** PostgreSQL driver (`postgresql+asyncpg://...`).
   - All repository methods are `async def` using `await session.execute(...)`, encapsulating PostgreSQL queries, transactions, and future `pgvector` similarity searches.
4. **Integration Layer (`integrations/kapruka_mcp/`):**
   - Encapsulates the read-only Streamable HTTP MCP client (`mcp` Python SDK) for Kapruka, rate-limit throttling, and defensive parsing of noisy catalog responses.
5. **Future AI / RAG Layer (`rag/` + `agent/`):**
   - **RAG (`rag/`):** Generates local `all-MiniLM-L6-v2` embeddings and executes hybrid retrieval (structured SQL constraints + `pgvector` cosine similarity over verified knowledge documents).
   - **Agent (`agent/`):** LangGraph state machine with tool-calling LLM that clarifies user needs, invokes discovery/comparison/offer tools (backed by `services/`), and produces explainable recommendations grounded strictly in verified database records.

---

## 2. Database Design

The schema explicitly separates **product families** (chassis/series), **exact product configurations** (specific SKU/MTM/part number), **technical specifications** (authoritative manufacturer data), and **retailer listings / price observations** (Kapruka market data).

### 2.1 `manufacturers`
- `id` (`UUID` or `SERIAL` PK)
- `name` (`VARCHAR(100)`, unique, not null — e.g., `ASUS`, `Lenovo`, `HP`, `Dell`, `Acer`)
- `support_portal_url` (`TEXT`, nullable)
- `created_at` (`TIMESTAMPTZ`, not null)

### 2.2 `product_families`
Represents a laptop model series/chassis platform (e.g., *Lenovo IdeaPad Slim 3 15IRU8*, *ASUS Vivobook 15 F1504V*), **not** a specific retail configuration.
- `id` (`UUID` PK)
- `manufacturer_id` (`FK -> manufacturers.id`, not null)
- `family_name` (`VARCHAR(150)`, not null)
- `series` (`VARCHAR(100)`, nullable — e.g., `Vivobook`, `IdeaPad`, `ProBook`, `Inspiron`, `Aspire`)
- `model_year` (`SMALLINT`, nullable)
- `category` (`VARCHAR(50)`, not null, default `'laptop'`)
- `created_at`, `updated_at` (`TIMESTAMPTZ`)
- **Constraints:**
  - Unique `(manufacturer_id, family_name)`
  - Unique `(id, manufacturer_id)` *(target for composite foreign key from `product_configurations`)*

### 2.3 `product_configurations`
Represents **one exact hardware configuration** identified by a manufacturer SKU/part code.
- `id` (`UUID` PK)
- `manufacturer_id` (`FK -> manufacturers.id`, not null)
- `family_id` (`UUID`, not null)
- `canonical_name` (`VARCHAR(255)`, not null — e.g., `ASUS Vivobook 15 F1504VA (i3-1315U / 8GB / 512GB)`)
- `manufacturer_sku` (`VARCHAR(100)`, not null, normalized uppercase/trimmed — e.g., `90NB...`, Lenovo MTM `82X700...`, Acer `NX...`, HP `...#ABA`)
- `identifier_type` (`VARCHAR(40)`, not null, normalized lowercase/trimmed — supported values: `mtm`, `part_number`, `sku`; individual-device identifiers such as Dell Service Tags are **not** configuration identifiers)
- `region_code` (`VARCHAR(20)`, nullable, normalized uppercase/trimmed — e.g., `LK`, `APAC`, `SG`, `GLOBAL`, or `NULL` if unspecified)
- `is_active` (`BOOLEAN`, not null, default `true`)
- `created_at`, `updated_at` (`TIMESTAMPTZ`)
- **Referential Consistency & Uniqueness Constraints:**
  - **Composite Foreign Key:** `FOREIGN KEY (family_id, manufacturer_id) REFERENCES product_families(id, manufacturer_id)` — enforces at the database level that a configuration's `manufacturer_id` always matches its parent `product_families.manufacturer_id`.
  - Unique `(id, manufacturer_id)` *(target for composite foreign key from `specification_provenance`)*
  - Partial unique index on `(manufacturer_id, identifier_type, manufacturer_sku, region_code) WHERE region_code IS NOT NULL`
  - Partial unique index on `(manufacturer_id, identifier_type, manufacturer_sku) WHERE region_code IS NULL`
  - *(This ensures identical SKU strings from different manufacturers or different identifier types never collide, while treating `region_code IS NULL` unambiguously as one global/unspecified entry per `(manufacturer_id, identifier_type, manufacturer_sku)`.)*

### 2.4 `product_specifications`
1-to-1 with `product_configurations`. **All hardware fields are nullable** so unknown or undocumented attributes are represented explicitly as `NULL` rather than guessed.
- `id` (`UUID` PK)
- `configuration_id` (`FK -> product_configurations.id`, unique, not null)
- `cpu_brand` (`VARCHAR(40)`, nullable — e.g., `Intel`, `AMD`, `Apple`)
- `cpu_model` (`VARCHAR(120)`, nullable — e.g., `Core i3-1315U`)
- `cpu_generation` (`VARCHAR(40)`, nullable)
- `gpu_type` (`VARCHAR(30)`, nullable — `integrated` | `dedicated` | `unknown`)
- `gpu_model` (`VARCHAR(120)`, nullable)
- `ram_gb` (`SMALLINT`, nullable)
- `ram_type` (`VARCHAR(40)`, nullable — e.g., `DDR4`, `DDR5`, `LPDDR5`)
- `ram_upgradable` (`BOOLEAN`, nullable — `NULL` = unknown)
- `max_ram_gb` (`SMALLINT`, nullable)
- `storage_gb` (`INTEGER`, nullable)
- `storage_type` (`VARCHAR(40)`, nullable — e.g., `NVMe PCIe 4.0 SSD`)
- `storage_slots` (`SMALLINT`, nullable)
- `display_size_in` (`NUMERIC(4,2)`, nullable)
- `display_resolution` (`VARCHAR(40)`, nullable — e.g., `1920x1080`)
- `display_panel` (`VARCHAR(40)`, nullable — e.g., `IPS`, `TN`, `OLED`)
- `display_refresh_hz` (`SMALLINT`, nullable)
- `battery_wh` (`NUMERIC(5,2)`, nullable)
- `weight_kg` (`NUMERIC(4,2)`, nullable)
- `os_installed` (`VARCHAR(80)`, nullable — e.g., `Windows 11 Home`, `FreeDOS`, `No OS`)
- `ports_json` (`JSONB`, nullable — structured port counts, e.g., `{"usb_c": 1, "usb_a": 2, "hdmi": "1.4"}`)
- `additional_specs_json` (`JSONB`, nullable — Wi-Fi version, webcam, keyboard backlight, etc.)
- `updated_at` (`TIMESTAMPTZ`, not null)

### 2.5 `manufacturer_source_documents`
Tracks official documents consulted to verify specifications.
- `id` (`UUID` PK)
- `manufacturer_id` (`FK -> manufacturers.id`, not null)
- `document_title` (`VARCHAR(255)`, not null)
- `source_type` (`VARCHAR(50)`, not null — `official_psref`, `official_quickspecs`, `official_spec_pdf`, `official_techspec_page`, `official_manual_pdf`)
- `source_url` (`TEXT`, not null)
- `document_scope` (`VARCHAR(30)`, not null — `exact_sku` | `family_platform`)
- `retrieved_at` (`TIMESTAMPTZ`, not null)
- `notes` (`TEXT`, nullable)
- **Constraint:** Unique `(id, manufacturer_id)` *(target for composite foreign key from `specification_provenance`)*

### 2.6 `specification_provenance`
Tracks verification status and **field-level** provenance linking each configuration to its supporting official manufacturer source documents.
- `id` (`UUID` PK)
- `manufacturer_id` (`FK -> manufacturers.id`, not null)
- `configuration_id` (`UUID`, not null)
- `source_document_id` (`UUID`, not null)
- `verification_status` (`VARCHAR(30)`, not null — `verified` | `partial` | `unverified` | `conflicting` | `deprecated`)
- `verified_fields_json` (`JSONB`, not null, default `'[]'` — explicit list of `product_specifications` column names evidenced by this document, e.g., `["cpu_model", "ram_gb", "storage_gb", "display_size_in"]`)
- `conflicting_fields_json` (`JSONB`, not null, default `'[]'` — explicit list of disputed `product_specifications` column names when `verification_status = 'conflicting'`, e.g., `["cpu_model"]`)
- `verified_by` (`VARCHAR(100)`, not null — human curator identifier)
- `verified_at` (`TIMESTAMPTZ`, not null)
- `conflict_notes` (`TEXT`, nullable — populated when `verification_status = 'conflicting'`)
- **Manufacturer Consistency Constraints:**
  - `FOREIGN KEY (configuration_id, manufacturer_id) REFERENCES product_configurations(id, manufacturer_id)`
  - `FOREIGN KEY (source_document_id, manufacturer_id) REFERENCES manufacturer_source_documents(id, manufacturer_id)`
  - *(Guarantees at the PostgreSQL level that a `specification_provenance` row cannot link a `product_configurations` record to a `manufacturer_source_documents` record from a different manufacturer.)*

#### Effective Configuration Verification Status & Field-Level Conflict Rules
- **Minimum Core Specification Fields:** `cpu_brand`, `cpu_model`, `ram_gb`, `storage_gb`, `display_size_in`, `display_resolution`.
- When determining a configuration's **effective status** for API discovery, comparisons, and RAG indexing, `deprecated` (superseded) provenance rows are ignored as historical audit evidence; only active rows (`verification_status != 'deprecated'`) are evaluated:
- **Effective Verified Fields:** `(union of verified_fields_json across active 'verified'/'partial' rows) MINUS (union of conflicting_fields_json across active 'conflicting' rows)`. A conflict on one field (e.g., `cpu_model`) suppresses **only** that disputed field without invalidating unrelated verified fields (e.g., `ram_gb`, `storage_gb`).
- **Unknown / Undocumented Fields:** Any undocumented field remains `NULL` in `product_specifications` and must never be treated as verified.
- **Effective Status Derivation:**
  - **`unverified`:** Zero active provenance rows (including when all rows are `deprecated`), or zero effective verified fields and no conflicts. **Excluded** from public discovery, comparisons, and RAG.
  - **`conflicting`:** Active `'conflicting'` rows exist and **no** uncontested effective verified fields remain. **Excluded** from public discovery and RAG until resolved.
  - **`verified` (Fully Verified):** No active `'conflicting'` rows, at least one active `'verified'` row, **all six core specification fields** (`cpu_brand`, `cpu_model`, `ram_gb`, `storage_gb`, `display_size_in`, `display_resolution`) are populated and supported by official manufacturer evidence in the effective verified set, and every other populated specification field is also supported. **Eligible** for public discovery, comparisons, and RAG.
  - **`partial` (Partially Verified):** At least one uncontested effective verified field exists, but evidence is incomplete (e.g., one or more core fields are `NULL`/unverified, another populated field lacks supporting evidence, or an unresolved field-level conflict suppresses specific fields with `has_unresolved_conflicts = true`, `conflicting_fields = [...]`). **Eligible** for public discovery and RAG, strictly restricted to the uncontested effective verified fields; unsupported or conflicting fields must be surfaced as `NULL` / `"Unknown / conflicting"` and excluded from RAG chunks.

### 2.7 `retailer_listings`
Represents a listing on **Kapruka** (sole retailer integration in current scope). Can exist even before it is matched to a canonical configuration.
- `id` (`UUID` PK)
- `retailer_name` (`VARCHAR(50)`, not null, default `'kapruka'`)
- `external_product_id` (`VARCHAR(120)`, not null — e.g., `EF_PC_ELEC0V701POD00552`)
- `configuration_id` (`FK -> product_configurations.id`, nullable — `NULL` until matched)
- `match_status` (`VARCHAR(30)`, not null, default `'candidate_review'` — `matched_verified` | `candidate_review` | `unmatched` | `rejected`)
- `listing_title` (`VARCHAR(300)`, not null)
- `product_url` (`TEXT`, not null)
- `vendor_name` (`VARCHAR(120)`, nullable — e.g., `Thinex`)
- `island_wide_delivery` (`BOOLEAN`, nullable)
- `is_active` (`BOOLEAN`, not null, default `true`)
- `last_seen_at` (`TIMESTAMPTZ`, not null)
- **Constraint:** Unique `(retailer_name, external_product_id)`.

### 2.8 `price_observations`
Append-only historical log of price and availability snapshots from Kapruka MCP.
- `id` (`UUID` PK)
- `listing_id` (`FK -> retailer_listings.id`, not null)
- `sync_log_id` (`FK -> sync_logs.id`, nullable)
- `price_amount` (`NUMERIC(12,2)`, not null)
- `compare_at_price` (`NUMERIC(12,2)`, nullable)
- `currency` (`CHAR(3)`, not null, default `'LKR'`)
- `availability_status` (`VARCHAR(20)`, not null — `CHECK (availability_status IN ('in_stock', 'out_of_stock', 'unknown'))`)
- `stock_level` (`VARCHAR(30)`, nullable — `low` | `medium` | `high` | `NULL` when unknown)
- `observed_at` (`TIMESTAMPTZ`, not null)
- **Index:** `(listing_id, observed_at DESC)` for fast latest-offer and price-history queries.
- **Append-Only Protection:** Enforced in both the repository layer (insert-only methods; no `update` or `delete`) and at the database level via a lightweight PostgreSQL `BEFORE UPDATE OR DELETE` trigger that raises an exception on mutation attempts.

### 2.9 `sync_logs`
Records every read-only Kapruka MCP synchronization run.
- `id` (`UUID` PK)
- `source` (`VARCHAR(50)`, not null, default `'kapruka_mcp'`)
- `trigger_type` (`VARCHAR(30)`, not null — `manual` | `scheduled`)
- `started_at` (`TIMESTAMPTZ`, not null)
- `finished_at` (`TIMESTAMPTZ`, nullable)
- `status` (`VARCHAR(30)`, not null — `running` | `success` | `partial_success` | `failed`)
- `requests_made` (`INTEGER`, not null, default `0`)
- `listings_checked` (`INTEGER`, not null, default `0`)
- `observations_recorded` (`INTEGER`, not null, default `0`)
- `error_summary` (`TEXT`, nullable)

### 2.10 `admin_audit_logs`
Lightweight audit trail for manual curation actions (spec verification, conflict resolution, Kapruka listing-to-configuration matching).
- `id` (`UUID` PK)
- `actor` (`VARCHAR(100)`, not null)
- `action` (`VARCHAR(60)`, not null — e.g., `verify_specs`, `link_listing`, `reject_listing`, `flag_conflict`)
- `target_table` (`VARCHAR(60)`, not null)
- `target_id` (`UUID`, not null)
- `details_json` (`JSONB`, nullable)
- `created_at` (`TIMESTAMPTZ`, not null)

### 2.11 `product_knowledge_documents` *(RAG / `pgvector` Readiness)*
Stores curated, verified text chunks derived strictly from verified configurations and official manufacturer notes, paired with `all-MiniLM-L6-v2` embeddings.
- `id` (`UUID` PK)
- `configuration_id` (`FK -> product_configurations.id`, not null)
- `source_document_id` (`FK -> manufacturer_source_documents.id`, nullable)
- `doc_type` (`VARCHAR(50)`, not null — `spec_summary` | `use_case_notes` | `tradeoff_notes`)
- `content` (`TEXT`, not null)
- `embedding` (`VECTOR(384)`, nullable — populated in RAG phase)
- `metadata_json` (`JSONB`, not null, default `'{}'`)
- `updated_at` (`TIMESTAMPTZ`, not null)

---

## 3. Database Relationships

- **One-to-Many (`manufacturers` -> `product_families`):** A manufacturer produces multiple laptop families.
- **One-to-Many (`product_families` -> `product_configurations`):** One family (e.g., *Vivobook 15 F1504V*) has multiple exact SKU configurations.
- **One-to-One (`product_configurations` -> `product_specifications`):** Each exact configuration has one structured specification record.
- **Many-to-Many via `specification_provenance` (`product_configurations` <-> `manufacturer_source_documents`):** A configuration can be verified by multiple official documents (e.g., PSREF sheet + user manual for port details), and one platform document can support multiple configurations.
- **One-to-Many (`product_configurations` -> `retailer_listings`):** A verified configuration can have zero, one, or more Kapruka listings (e.g., different vendors on Kapruka). Unmatched Kapruka listings have `configuration_id = NULL`.
- **One-to-Many (`retailer_listings` -> `price_observations`):** Each listing accumulates append-only historical price and stock snapshots over time.
- **One-to-Many (`sync_logs` -> `price_observations`):** Every observation recorded during a sync job links back to its `sync_logs` entry.
- **One-to-Many (`product_configurations` -> `product_knowledge_documents`):** Each verified configuration can have one or more chunked knowledge documents for `pgvector` semantic search.

```mermaid
erDiagram
    manufacturers ||--o{ product_families : "produces"
    manufacturers ||--o{ product_configurations : "identifies"
    manufacturers ||--o{ manufacturer_source_documents : "publishes"
    product_families ||--o{ product_configurations : "has_variants"
    product_configurations ||--|| product_specifications : "has_specs"
    product_configurations ||--o{ specification_provenance : "verified_by"
    manufacturer_source_documents ||--o{ specification_provenance : "evidences"
    product_configurations ||--o{ retailer_listings : "listed_as"
    retailer_listings ||--o{ price_observations : "records"
    sync_logs ||--o{ price_observations : "produces"
    product_configurations ||--o{ product_knowledge_documents : "indexed_in"
    manufacturer_source_documents ||--o{ product_knowledge_documents : "grounds"
```

---

## 4. Data Integrity and Validation

1. **Duplicate Configurations:** Enforced via partial unique indexes on `(manufacturer_id, identifier_type, manufacturer_sku, region_code)` (`WHERE region_code IS NOT NULL`) and `(manufacturer_id, identifier_type, manufacturer_sku)` (`WHERE region_code IS NULL`). Services normalize `manufacturer_sku` (trimmed uppercase), `identifier_type` (trimmed lowercase), and `region_code` (trimmed uppercase or `NULL`) before lookup/insert, preventing cross-manufacturer SKU collisions while keeping `NULL` region codes unambiguous.
2. **Manufacturer Identifiers & Regional Variants:** `product_configurations` stores `manufacturer_id`, `identifier_type`, `manufacturer_sku`, and `region_code` (e.g., `LK`, `APAC`, `GLOBAL`, or `NULL`). Two regional variants with different bundled OS or RAM share a `product_families` parent but remain distinct `product_configurations`.
3. **Missing or Unknown Specifications:** All spec columns in `product_specifications` are nullable. API responses and future agent tools must return `null` / `"Unknown (not documented)"` rather than defaulting to `0` or guessing.
4. **Conflicting Manufacturer Information:** If two official documents disagree on specific attributes (e.g., `cpu_model`), the disputed fields are recorded in `specification_provenance.conflicting_fields_json` with `verification_status = 'conflicting'` and `conflict_notes`. Disputed fields are suppressed from verified outputs and RAG chunks, while unrelated verified fields (e.g., `ram_gb`, `storage_gb`) remain valid.
5. **Unverified, Deprecated & Partially Verified Information:** Effective status is derived from active (`!= 'deprecated'`) provenance rows. Only configurations with effective status `'verified'` or `'partial'` are eligible for public discovery; `'unverified'` and fully `'conflicting'` records remain hidden until curated. For `'partial'` configurations, only uncontested fields in `verified_fields_json` may appear in RAG knowledge documents or recommendation claims.
6. **Incorrect Product-to-Retailer Matching:** Kapruka listings are **never** auto-published as verified matches based solely on fuzzy title matching. New Kapruka items enter as `match_status = 'candidate_review'` and require human/admin confirmation (`matched_verified`)—and `admin_audit_logs` records who approved the link.
7. **Unknown Retailer Availability:** When Kapruka MCP omits `in_stock` or returns an unparseable stock value, `price_observations.availability_status` is recorded as `'unknown'`—never coerced to `'out_of_stock'` or `false`.
8. **Stale Prices and Availability:** Every offer response computes `age_hours = now() - observed_at`. If older than a configurable freshness threshold (e.g., 24 hours), the API sets `is_stale = true` and surfaces the `observed_at` timestamp rather than presenting old prices as live.
9. **Historical Price Observations:** `price_observations` is strictly append-only; updates never overwrite prior rows, protected by insert-only repository methods and a PostgreSQL `BEFORE UPDATE OR DELETE` trigger.

---

## 5. Data Provenance

- **Authoritative Technical Specs:** Official manufacturer documentation (`psref.lenovo.com`, HP QuickSpecs/PartSurfer, Dell Setup & Specifications PDFs, ASUS `/techspec/`, Acer datasheets) is the **only** authoritative source for hardware specifications. Family-level pages alone are not treated as proof of an exact retail configuration without matching SKU/part identifiers.
- **Provenance Chain:** Every verified configuration links through `specification_provenance` to `manufacturer_source_documents` (`source_type`, `source_url`, `document_scope`, `retrieved_at`) and records `verified_by` and `verified_at`.
- **Sole Retailer Integration:** Kapruka (`retailer_name = 'kapruka'`) is the only retailer source in scope. Kapruka data is strictly confined to `retailer_listings` and `price_observations` (price, currency, stock, delivery scope, URL) and never overwrites `product_specifications`.

---

## 6. Kapruka MCP Integration

The integration is **strictly read-only** and uses the official Python `mcp` SDK (`streamable_http_client`) against `https://mcp.kapruka.com/mcp`.

### 6.1 Allowed Tools vs. Prohibited Tools
- **Allowed (Read-Only):**
  - `kapruka_get_product`: Primary tool for refreshing known, matched `external_product_id`s (exact LKR price, `compare_at_price`, `in_stock` mapped to `availability_status` [`in_stock` | `out_of_stock` | `unknown`], `stock_level`, `delivery.island_wide`, `url`).
  - `kapruka_search_products`: Used sparingly for curated candidate discovery (`q="laptop"`, `in_stock_only`, `min_price`, `max_price`), accounting for the 3-page pagination cap and noisy keyword matching.
  - `kapruka_list_categories` & `kapruka_check_delivery`: Optional metadata / Sri Lankan city delivery checks.
- **Strictly Prohibited:** `kapruka_create_order`, `kapruka_track_order` (unless user-supplied later, out of scope now), and any checkout, payment, or personal-data transmission.

### 6.2 Handling Documented Limitations (`docs/data_sources.md`)
- **Noisy Search Results:** Filter out accessories (stands, bags, skins) during candidate review; never ingest search hits directly into `product_configurations`.
- **3-Page Pagination Cap:** Do not attempt full-catalog enumeration. Refresh known matched `external_product_id`s directly via `kapruka_get_product` (which bypasses search pagination).
- **Rate Limits (60 req/min) & 30-Min Server Cache:** Enforce a client-side token-bucket / minimum delay (e.g., max 30 req/min to stay well below the 60 req/min IP cap) and avoid polling more frequently than every 30–60 minutes.
- **Missing Freshness Timestamp:** Because Kapruka MCP does not return a record `updated_at`, RecoSmart records `observed_at = UTC now()` when our sync receives the response.

---

## 7. API Design

All endpoints are prefixed with `/api/v1` and use Pydantic v2 schemas for strict validation.

| Method | Endpoint | Purpose | Key Validation / Behaviour |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health` | Service & PostgreSQL/`pgvector` health check | Returns DB connectivity status |
| `GET` | `/api/v1/products` | Discover & filter verified configurations | Filters: `min_price`, `max_price`, `cpu_brand`, `min_ram_gb`, `min_storage_gb`, `gpu_type`, `in_stock_only`, `exclude_stale`, `sort`, `limit`, `offset`; returns only `verified`/`partial` configs |
| `GET` | `/api/v1/products/{config_id}` | Full configuration details, specs, provenance & latest offer | Explicit `null` for unknown specs; includes field-level `provenance` list and `staleness` metadata |
| `POST` | `/api/v1/products/compare` | Side-by-side comparison of 2–4 `config_id`s | Validates 2 <= count <= 4; aligns specs and highlights explicit trade-offs & missing fields |
| `GET` | `/api/v1/products/{config_id}/offers` | Current Kapruka listing(s) for a configuration | Returns `matched_verified` listings with `availability_status` (`in_stock` / `out_of_stock` / `unknown`), `observed_at`, and `is_stale` flag |
| `GET` | `/api/v1/listings/{listing_id}/price-history` | Historical LKR price & stock timeline | Optional `days` query param (1–365); ordered by `observed_at DESC` |
| `POST` | `/api/v1/admin/sync/kapruka` | Trigger read-only refresh of tracked Kapruka listings | Refreshes known `external_product_id`s via `kapruka_get_product`; writes `sync_logs` & `price_observations` |
| `POST` | `/api/v1/admin/listings/{listing_id}/match` | Link/reject a Kapruka listing to a `product_configuration` | Validates `match_status` transition; writes `admin_audit_logs` |

### 7.1 Deterministic Price Filtering, Freshness & Availability Rules
`/api/v1/products` evaluates retailer offers using the following exact sequence per configuration:

1. **Latest Observation Per Active Listing:** For each active matched listing (`retailer_listings.is_active = true AND match_status = 'matched_verified'`), select the single latest `price_observations` row (`ORDER BY observed_at DESC LIMIT 1`).
2. **Freshness Gate (`exclude_stale`):**
   - If `exclude_stale=true`, **discard** any listing whose latest observation has `age_hours > FRESHNESS_THRESHOLD_HOURS` (default `24`). **Never** fall back to or substitute an older observation.
   - If `exclude_stale=false` (default), retain the latest observation and mark `is_stale = true` when `age_hours > 24` so curated items remain visible between manual syncs.
3. **Availability Filter (`in_stock_only`):** If `in_stock_only=true`, retain only listings whose selected observation has `availability_status = 'in_stock'` (`'out_of_stock'` and `'unknown'` are both excluded). When `in_stock_only=false`, `'unknown'` listings remain included and explicitly report `availability_status: "unknown"`.
4. **Representative Price Selection (Multiple Active Listings):** Among the remaining qualifying listings for a configuration, prefer listings with `availability_status = 'in_stock'` if at least one exists (otherwise consider all remaining qualifying listings), and select the **lowest `price_amount`** (tie-breaking by newest `observed_at`).
5. **Price Bounds & Zero-Qualifying-Offer Handling:** Apply `min_price`, `max_price`, and price sorting (`sort=price_asc|price_desc`) against that representative `price_amount`. If a configuration has **no** qualifying observation after Steps 1–3 (e.g., no matched listing, or `exclude_stale=true` and no fresh observations remain), it is **excluded** whenever `min_price`, `max_price`, `in_stock_only=true`, or `exclude_stale=true` is active; when none of those offer filters are active, the configuration remains visible with `latest_offer: null`.

*(Admin endpoints will be protected by a local/environment-configured admin token or disabled in public read-only mode, using `.env` configuration—never hardcoded secrets.)*

---

## 8. RAG and Vector Database Readiness

The database and service layers are designed to support the planned AI stack without refactoring core tables later:

1. **PostgreSQL + `pgvector`:** Alembic initial migration enables `CREATE EXTENSION IF NOT EXISTS vector;`. `product_knowledge_documents.embedding` uses `VECTOR(384)` to match `sentence-transformers/all-MiniLM-L6-v2` (384-dimensional normalized embeddings, local CPU-friendly execution).
2. **Verified Knowledge Documents Only:** Knowledge documents are generated **only** from `verified` or `partial` `product_specifications` and curated `manufacturer_source_documents`—never from unverified retailer descriptions. For `partial` configurations, the document builder **must** restrict generated `content` to fields explicitly listed in `verified_fields_json` across non-conflicting provenance rows, ensuring unsupported specs never enter RAG chunks.
3. **Hybrid Retrieval Pattern:**
   - **Step 1 (Structured SQL Pre-Filter):** Narrow `product_configurations` using hard constraints (e.g., `ram_gb >= 16`, latest Kapruka `price_amount <= 350000`, `availability_status = 'in_stock'`).
   - **Step 2 (`pgvector` Semantic Ranking):** Compute cosine distance (`<=>`) against `product_knowledge_documents.embedding` filtered to the candidate `configuration_id` set.
4. **LangChain & LangGraph Integration:** Future LangGraph nodes will wrap `services/` methods as LangChain `@tool` functions (`search_verified_laptops`, `get_laptop_details`, `compare_laptops`, `check_kapruka_offer`), keeping all tool outputs grounded in PostgreSQL and provenance-tagged.

---

## 9. Testing Strategy

Automated tests will use `pytest` (with `httpx.AsyncClient` / FastAPI `TestClient`) across three tiers:

1. **Unit Tests (`tests/unit/`):**
   - Pydantic schema validation (nullable specs, invalid price ranges, comparison item bounds 2–4).
   - Staleness calculation, Kapruka response normalization, and noise-filtering logic.
   - Rate-limiter behaviour.
2. **Database & Migration Tests (`tests/db/`):**
   - Async SQLAlchemy (`asyncpg`) repository tests and Alembic upgrade/downgrade verification against a local PostgreSQL + `pgvector` test database.
   - Partial unique constraints (`(manufacturer_id, identifier_type, manufacturer_sku, region_code)` with `NULL` and non-`NULL` region handling), `(retailer_name, external_product_id)` uniqueness, foreign-key integrity, PostgreSQL append-only trigger rejection on `price_observations` updates/deletes, and `VECTOR(384)` column/query readiness.
3. **Integration Tests (`tests/integration/`):**
   - End-to-end FastAPI endpoint tests (`/health`, `/products`, `/products/{id}`, `/products/compare`, `/offers`, `/price-history`).
   - Mocked Kapruka MCP client tests verifying that sync runs create `sync_logs`, append `price_observations`, never auto-verify matches, and never call prohibited write tools.

---

## 10. Implementation Roadmap

1. **Stage 1 — Backend Project & DB Foundation:** Create `backend/` structure, `pyproject.toml`, `.env.example`, SQLAlchemy base/session, and Alembic setup with `pgvector`.
2. **Stage 2 — Core ORM Models & Initial Migration:** Implement the 11 tables, constraints, indexes, and verify migrations + DB tests.
3. **Stage 3 — Seed Curated Verified Catalogue:** Create a validated seed loader for the initial ~10–15 verified Sri Lanka-relevant laptop configurations with official manufacturer provenance.
4. **Stage 4 — Read-Only Kapruka MCP Adapter & Sync Service:** Implement `integrations/kapruka_mcp/`, rate-limited refresh of matched listings, `sync_logs`, and `price_observations` with mocked MCP tests.
5. **Stage 5 — FastAPI REST Endpoints & Comparison Service:** Implement `/api/v1/` discovery, detail, comparison, offer, price-history, and admin matching endpoints with full `pytest` coverage.
6. **Stage 6 — RAG Embeddings & LangGraph Agent (Next Major Phase):** Implement `all-MiniLM-L6-v2` embedding generation, hybrid retrieval, and LangChain/LangGraph conversational workflow.
