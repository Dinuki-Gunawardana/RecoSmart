# RecoSmart — Official Manufacturer Documentation Feasibility

## 1. Investigation Date
- **Date:** 2026-12-09 (Asia/Colombo, UTC+05:30)
- **Phase:** Phase 1, Task 2 — Official Manufacturer Documentation Feasibility
- **Scope:** Publicly accessible official documentation and support portals for **ASUS, Lenovo, HP, Dell, and Acer** (no web scraping, no bypassing access restrictions, no partner-portal requests).

---

## 2. Summary Comparison

| Manufacturer | Primary Official Spec Portals | Documentation Formats | Exact Configuration Identifier | Public Unauthenticated Product API? |
| :--- | :--- | :--- | :--- | :--- |
| **ASUS** | `asus.com/support/`, `asus.com/support/accessory-finder/`, product `/techspec/` pages | HTML, downloadable PDF manuals | Part Number (`90NB...`), Model/Sub-model (e.g., `F1504V`), Serial Number | **No** public open API verified |
| **Lenovo** | `psref.lenovo.com` (PSREF), `pcsupport.lenovo.com` | HTML, downloadable **PDF** & **Excel (`.xlsx`)** exports, PSREF Books (PDF) | **MTM** (10-char Machine Type Model, e.g., `21KC00C1SG`) | **No** public REST API or bulk feed; native `.xlsx`/PDF export in PSREF |
| **HP** | `hp.com/go/quickspecs`, `support.hp.com`, `partsurfer.hp.com` | HTML, **QuickSpecs PDFs**, Service/User Manuals (PDF) | **Product Number / SKU** (e.g., `12345A#ABA`), Serial Number | **No** open unauthenticated API (Partner/Developer APIs on `developers.hp.com` require authorization) |
| **Dell** | `dell.com/support/manuals`, `dell.com/support` | **Setup & Specifications** (HTML & PDF), User/Service Manuals (PDF) | **Service Tag** (unit-exact), Model + configuration/SKU | **No** open unauthenticated spec API (`developer.dell.com/apis` Catalog/TechDirect APIs require registration/Premier access) |
| **Acer** | `acer.com/us-en/support` (Support & Drivers), regional `acer.com` product pages | HTML, User Manuals & Datasheets (PDF) | **Part Number (`NX.xxxxx.xxx`)**, Serial Number / SNID | **No** public open API verified (B2B feeds are partner-only) |

---

## 3. Manufacturer-by-Manufacturer Findings

### 3.1 ASUS
- **Official Source URLs:**
  - Support & Download Center: `https://www.asus.com/support/`
  - Model/Part Identification Guide: `https://www.asus.com/support/Article/565/`
  - Accessory & Part Finder: `https://www.asus.com/support/accessory-finder/`
  - Regional Product Tech Specs Pages: `https://www.asus.com/[Region]/[Category]/[Series]/[Model-Name]/techspec/`
- **Available Documentation Types:** Dynamic HTML tech-spec pages, downloadable PDF user manuals and safety guides, and part-lookup views.
- **Model / Configuration Identification:**
  - Marketing names (e.g., *ASUS Vivobook 15*) cover multiple hardware builds.
  - Exact notebook configurations are identified by the **`90NB...` Part Number**, specific **sub-model code** (e.g., `F1504V` / `X1504VA`), or **Serial Number**.
- **Verified Specification Fields:** Product tech-spec pages and support lookups document processor, graphics (GPU), memory (RAM), storage, display, and I/O ports; battery, weight, and OS are also standard on `/techspec/` pages (exact field completeness varies by model page).
- **Accessibility & Limitations:** Product pages are dynamically rendered (JS/internal JSON). Family `/techspec/` pages list *possible* configurations ("Up to...") rather than guaranteeing a single retail SKU's exact RAM/SSD unless matched to a `90NB` part number or retailer SKU.
- **Public Structured Data API:** None verified.

### 3.2 Lenovo
- **Official Source URLs:**
  - Product Specifications Reference (PSREF): `https://psref.lenovo.com/`
  - Support Portal: `https://pcsupport.lenovo.com/`
- **Available Documentation Types:** Structured HTML specification tables, individual model **PDF** datasheets, **PSREF Books** (PDF by product line), and **Excel (`.xlsx`)** comparison exports (up to 10 models at a time).
- **Model / Configuration Identification:**
  - **MTM (Machine Type Model):** 10-character code (e.g., `21KC00C1SG`) uniquely identifies an exact regional factory configuration.
  - **MT (Machine Type) / Model Family:** Identifies the broader platform matrix and regional variants (e.g., *ThinkPad T16 Gen 3*, *IdeaPad 1 15IRU7*).
- **Verified Specification Fields:** PSREF is the most structured public reference among the five manufacturers, covering processor, graphics/GPU, memory (soldered vs. SO-DIMM slots, max capacity), storage (M.2 slots/specs), display (size, resolution, panel type, nits, color gamut), battery, weight, ports, and operating system.
- **Accessibility & Limitations:** `psref.lenovo.com` is a dynamic single-page application. While internal JSON endpoints power the UI, they are undocumented/unsupported for automated harvesting and subject to change or bot mitigation. Manual Excel/PDF export is officially supported.
- **Public Structured Data API:** **None.** Lenovo does not provide a public REST API or open bulk CSV/XML/JSON feed for PSREF.

### 3.3 HP
- **Official Source URLs:**
  - HP QuickSpecs Portal: `https://www.hp.com/go/quickspecs`
  - HP Support & Manuals: `https://support.hp.com/`
  - HP PartSurfer: `https://partsurfer.hp.com/`
  - HP Developer Portal: `https://developers.hp.com/`
- **Available Documentation Types:**
  - **Commercial lines (`EliteBook`, `ProBook`, `ZBook`):** Detailed **QuickSpecs** (HTML/PDF) with processor matrices, memory caps, ports, and SKU tables.
  - **Consumer lines (`Pavilion`, `Envy`, `Spectre`, `Essential`):** Localized marketing spec sheets, support lookup pages, and PDF user/maintenance manuals (consumer lines often lack centralized QuickSpecs PDFs).
  - **HP PartSurfer:** Exact factory build sheets by SKU/serial number.
- **Model / Configuration Identification:**
  - **Product Number / SKU** with regional/localization suffix (e.g., `12345A#ABA`), or **Serial Number**.
- **Verified Specification Fields:** Processor, graphics/GPU, RAM, storage, display, battery, weight, ports, and operating system (with QuickSpecs providing the deepest structured matrix for commercial models).
- **Accessibility & Limitations:** Consumer laptop documentation is more fragmented across regions than commercial QuickSpecs.
- **Public Structured Data API:** **No open unauthenticated API.** HP operates the **HP Product Content API (Hermes)** and **PLT Browse APIs** via `developers.hp.com`, but these require partner/developer authorization.

### 3.4 Dell
- **Official Source URLs:**
  - Dell Product Manuals & Documents: `https://www.dell.com/support/manuals`
  - Dell Support Portal: `https://www.dell.com/support`
  - Dell Developer Portal: `https://developer.dell.com/apis`
- **Available Documentation Types:** **Setup and Specifications** guides (structured HTML pages and downloadable **PDFs**), User Manuals (PDF), and Service Manuals (PDF).
- **Model / Configuration Identification:**
  - **Marketing Model / Series** (e.g., *XPS 13*, *Latitude 5400*, *Inspiron 16*) maps to platform-level *Setup and Specifications* (which list *all supported* options/ranges for that chassis).
  - **Service Tag** (or specific Dell SKU/Order code) is required to resolve an individual unit's exact factory-shipped configuration.
- **Verified Specification Fields:** *Setup and Specifications* documents consistently include processor options, GPU/video, memory configurations, storage options, display options, battery, dimensions/weight, ports and connectors, and supported operating systems.
- **Accessibility & Limitations:** Because *Setup and Specifications* documents describe the *platform* (e.g., "Intel Core i5 or i7", "8 GB or 16 GB RAM"), a marketing model name alone cannot determine which specific CPU/RAM/SSD combination a Sri Lankan retailer is selling without SKU/config confirmation.
- **Public Structured Data API:** **No open unauthenticated spec-sheet API.** `developer.dell.com/apis` documents enterprise **Catalog APIs** (JSON/XML) and **TechDirect / Support APIs**, which require Dell Premier / partner registration.

### 3.5 Acer
- **Official Source URLs:**
  - Acer Support & Drivers Portal: `https://www.acer.com/us-en/support` (and regional `acer.com` portals)
- **Available Documentation Types:** HTML product/support pages, downloadable PDF **User's Manuals**, Quick Start Guides, and **Datasheets**.
- **Model / Configuration Identification:**
  - **Part Number (`NX.xxxxx.xxx`)** (e.g., `NX.KQGEG.002`) uniquely identifies an exact Acer laptop SKU/configuration.
  - **Serial Number / SNID** also resolves exact factory specs on the support portal.
- **Verified Specification Fields:** CPU configurations, RAM limits/capacity, storage options, display panels, I/O ports, and system details (availability of full datasheet PDFs varies by region and model).
- **Accessibility & Limitations:** Consumer pages are regionalized; exact configuration lookup requires the `NX.` part number or SNID.
- **Public Structured Data API:** **None.** Acer does not provide a public open REST API; product feeds (XML/CSV/Excel) are restricted to authorized B2B partners/vendors.

---

## 4. Cross-Cutting Findings & Gaps

1. **No Free Public Unauthenticated APIs:** None of the five manufacturers offer an open, unauthenticated REST API or bulk JSON/CSV feed for laptop specifications.
2. **Family-Level vs. SKU-Level Ambiguity:** Marketing names (e.g., *ASUS Vivobook 15*, *Dell Inspiron 15*, *Lenovo IdeaPad 5*) span dozens of regional hardware builds. Manufacturer family-level documentation must **not** be treated as proof of an exact retail configuration; verifying an exact configuration requires matching manufacturer identifiers (`MTM`, `90NB...`, `NX.xxxxx.xxx`, HP `#xxx` SKU) and supporting configuration-level documentation.
3. **Regional Variation (Sri Lanka Relevance):** Exact configurations sold in Sri Lanka (e.g., APAC/SG/LK regional SKUs) may differ from US/EU marketing pages in RAM, storage, display panel, or bundled OS (e.g., FreeDOS/No-OS vs. Windows 11 Home).
4. **Unverified Items (Recorded Rather Than Guessed):**
   - Exact rate-limit/anti-bot thresholds on each manufacturer's web portal (not probed, per non-scraping policy).
   - Whether partner API access (HP Hermes, Dell Catalog API) would ever be granted for an academic project (out of scope for Task 2).

---

## 5. Recommended Approach for Maintaining RecoSmart's Verified Product Catalogue

Given that **official manufacturer documentation** is our authoritative spec source, **Kapruka MCP** is our sole supplementary retailer integration, and **scraping is prohibited**, the cleanest, compliant, and most reliable architecture for RecoSmart is a **human-reviewed curated canonical catalog**:

1. **Curated Canonical Records in PostgreSQL + `pgvector`:**
   - Start with an initial target of approximately 10–15 carefully verified exact laptop configurations relevant to Sri Lanka (covering student, developer, business, and creator/gaming budgets; this is an initial target, not a permanent limit) curated manually from official manufacturer PDFs/spec pages (`psref.lenovo.com`, HP QuickSpecs, Dell Setup & Specifications PDFs, ASUS `/techspec/`, Acer datasheets).
   - Where available, export structured comparison tables natively (e.g., Lenovo PSREF `.xlsx`) or transcribe directly from official PDFs into a versioned local seed format (CSV/JSON) with strict schema validation.
2. **Mandatory Configuration Identifiers & Provenance:**
   - Store the exact manufacturer identifier (`mtm`, `part_number`, or `sku`) alongside the marketing model name so configurations are never conflated.
   - Require `source_type` (`official_manufacturer_pdf`, `official_manufacturer_page`, `psref_export`), `source_url`, `verified_by`, and `verified_at` on every catalog record.
3. **Hybrid Structured + Semantic Storage:**
   - **Structured SQL columns** (`cpu`, `gpu`, `ram_gb`, `storage_gb`, `display_size_in`, `battery_wh`, `weight_kg`, `os`, `ports`) power deterministic filtering and side-by-side trade-off comparisons.
   - **Sentence Transformers embeddings** over verified official summaries/notes power semantic RAG retrieval (e.g., *"quiet, lightweight coding laptop with good battery life"*).
4. **Supplementary Kapruka MCP Integration:**
   - Use Kapruka MCP at query time (or via short-lived, cache-aware lookups) only as a supplementary signal for local LKR pricing, stock status, and Sri Lankan delivery availability—never as the source of hardware specifications.
