# RecoSmart — Agentic AI-Powered Product Discovery and Decision Assistant

**RecoSmart** is an agentic AI-powered conversational product discovery and decision assistant for laptops and related computer hardware, targeting **Sri Lanka**. It combines strict SQL hardware filtering, official manufacturer specification provenance, PostgreSQL `pgvector` Retrieval-Augmented Generation (RAG), read-only Kapruka MCP retailer listings, and a React + Vite + TypeScript conversational frontend.

---

## 1. Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | React 19, Vite 6, TypeScript 5, Vitest, React Testing Library |
| **Backend & API** | Python 3.11, FastAPI, Pydantic v2, Uvicorn |
| **AI & Agent Orchestration** | LangChain, LangGraph (`StateGraph`, tool calling, deterministic fallback), Groq / Gemini free-tier providers |
| **Embeddings & RAG** | Sentence Transformers (`sentence-transformers/all-MiniLM-L6-v2`, 384-dim local embeddings), PostgreSQL + `pgvector` |
| **Database & Migrations** | PostgreSQL 16, SQLAlchemy 2.x (async / `asyncpg`), Alembic |
| **Retailer Integration** | Authorised read-only Kapruka MCP (`https://mcp.kapruka.com/mcp`) |
| **Backend Testing** | pytest, pytest-asyncio, httpx |

---

## 2. Architecture Overview

### Backend Architecture (`backend/`)
- **API Layer (`app/api/v1/`):** FastAPI routers for health (`/api/v1/health`), offers (`/api/v1/offers`), admin Kapruka sync (`/api/v1/admin`), and conversational assistant endpoints (`/api/v1/assistant/recommend`, `/api/v1/assistant/conversations*`).
- **Agent Layer (`app/agent/`):** LangGraph `StateGraph` (`graph.py`) with deterministic requirement extraction/merging (`extractor.py`), read-only catalogue/comparison/RAG tools (`tools.py`), multi-provider factory & transient failover (`llm.py`), claim validation against tool facts, and deterministic grounded fallback.
- **RAG Layer (`app/rag/`):** Local Sentence Transformers embedding provider (`embeddings.py`), provenance-grounded ingestion (`ingestion.py`), and `RecoSmartVectorRetriever` (`retriever.py`) scoped to SQL-eligible configuration IDs.
- **Services & Repositories (`app/services/`, `app/repositories/`):** Provenance masking (`provenance.py`), strict SQL product filtering & comparison (`products.py`), conversation persistence with `request_id` idempotency (`conversations.py`), and Kapruka MCP sync (`kapruka_sync.py`).
- **Database (`app/models/`, `app/db/`):** 11+ PostgreSQL tables including `manufacturers`, `product_families`, `product_configurations`, `product_specifications`, `manufacturer_source_documents`, `specification_provenance`, `retailer_listings`, `price_observations`, `product_knowledge_documents`, `conversations`, and `conversation_turns`.

### Frontend Architecture (`frontend/`)
- **API Client & Types (`src/api/client.ts`, `src/types/assistant.ts`):** Typed Fetch API wrapper matching FastAPI schemas, supporting `request_id` idempotency, network/HTTP error handling, and `/api` Vite dev proxy.
- **State Hook (`src/hooks/useRecoSmartChat.ts`):** Manages conversation lifecycle, active constraints, loading/error states, duplicate-submit prevention, and comparison selection.
- **UI Components (`src/components/`):**
  - `ConversationSidebar.tsx`: Health status pill, conversation list, new chat, mobile drawer.
  - `ChatWorkspace.tsx`: Conversational thread, clarification prompts, active constraint chips, response-mode/provider badges, Enter-to-send composer.
  - `RecommendationCards.tsx`: Provenance-masked hardware cards, Kapruka offer/availability badges, clickable manufacturer source citations, and comparison selection.
  - `ComparisonTable.tsx`: Responsive side-by-side comparison table for 2–4 configurations.
  - `RagCitationsPanel.tsx`: Displays retrieved RAG evidence and external source links (or honest empty state).
  - `DeleteConfirmDialog.tsx`: Accessible native `<dialog>` confirmation before deleting conversations.

---

## 3. Project Directory Structure

```text
RecoSmart/
├── AGENTS.md
├── README.md
├── .gitignore
├── backend/
│   ├── .env.example
│   ├── alembic.ini
│   ├── pyproject.toml
│   ├── requirements-lock.txt
│   ├── app/
│   │   ├── agent/
│   │   ├── api/v1/
│   │   ├── core/
│   │   ├── db/
│   │   ├── integrations/kapruka_mcp/
│   │   ├── models/
│   │   ├── rag/
│   │   ├── repositories/
│   │   ├── schemas/
│   │   └── services/
│   └── tests/
│       ├── db/
│       ├── integration/
│       └── unit/
├── docs/
│   ├── backend_architecture.md
│   ├── data_sources.md
│   ├── local_storage.md
│   └── manufacturer_sources.md
└── frontend/
    ├── .env.example
    ├── index.html
    ├── package.json
    ├── tsconfig.json
    ├── vite.config.ts
    └── src/
        ├── api/
        ├── components/
        ├── hooks/
        ├── styles/
        ├── test/
        ├── types/
        └── utils/
```

---

## 4. Prerequisites & Local Setup

### Prerequisites
- Python 3.11+
- PostgreSQL 16+ with `pgvector` extension enabled (`recosmart` and `recosmart_test` databases)
- Node.js 20+ and npm

### Backend Setup
1. Create and activate the virtual environment under `backend/.venv`, then install dependencies from `backend/pyproject.toml`.
2. Copy `backend/.env.example` to `backend/.env` and configure PostgreSQL credentials (never commit `.env` or API keys).
   - Leave `LLM_PRIMARY_PROVIDER="none"` and `LLM_SECONDARY_PROVIDER="none"` for zero-quota deterministic grounded mode, or configure free-tier `groq` / `gemini` keys locally.
3. Apply migrations and start FastAPI:
   ```powershell
   cd backend
   .\.venv\Scripts\alembic.exe upgrade head
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

### Frontend Setup
1. Copy `frontend/.env.example` to `frontend/.env` if you need to override `VITE_API_BASE_URL` (leave empty in local development to use the Vite `/api` proxy to `http://127.0.0.1:8000`).
2. Install dependencies and start the Vite dev server:
   ```powershell
   cd frontend
   npm install
   npm run dev
   ```
3. Open `http://localhost:5173`.

---

## 5. Running Tests & Builds

### Backend (`backend/`)
```powershell
.\.venv\Scripts\pytest.exe -q
```

### Frontend (`frontend/`)
```powershell
npm run typecheck
npm test
npm run build
```

---

## 6. Data-Source Policy, Limitations & Outstanding Stage 6 Issues

RecoSmart uses **only** official manufacturer documentation (Lenovo PSREF, HP QuickSpecs/Support, Acer Official Support) and the authorised read-only Kapruka MCP server. No website scraping or paid services are used.

### Known Outstanding Issues (Stage 6)
1. Live Groq-generated responses and tool calling have not been successfully verified (the single live smoke test triggered `failover_triggered=true` into `deterministic_fallback`).
2. The exact exception behind the previous Groq fallback was not captured in persisted server logs.
3. Current Kapruka MCP laptop listings do not match the 10 curated laptop configurations in `recosmart`.
4. Two older Kapruka accessory listings remained stale (>24 hours) at the last inspection.
5. Kapruka listings still require manual `candidate_review` matching before linking to curated SKUs.
6. RAG `use_case_notes` and `tradeoff_notes` documents are not populated (only official `spec_summary` documents are ingested).

---

## 7. Security, Reliability & Known Limitations

- **Secrets & Environment:** Database credentials and optional LLM API keys are stored solely in git-ignored `backend/.env` (`SecretStr` in `Settings`) and are never exposed in frontend code, logs, or API error responses.
- **SQL & Rendering Safety:** All database queries use SQLAlchemy 2.x ORM / parameterized queries; frontend external links (`RecommendationCards`, `RagCitationsPanel`) enforce `https:` via `getSafeExternalHref` with `rel="noopener noreferrer"`.
- **CORS & Local Proxy:** FastAPI intentionally omits wildcard CORS; local development routes frontend `/api/v1/*` requests through Vite's `/api` proxy (`frontend/vite.config.ts`). Separate-origin deployment in a future stage will require explicit `CORSMiddleware` allowlisting.
- **Historical Turn Persistence:** Reloading an older conversation via `GET /api/v1/assistant/conversations/{id}` restores chronological message text, `response_mode`, `active_constraints`, and `recommended_config_ids`, but does not persist full serialized offer or RAG citation objects per historical turn.
- **Data Freshness & Catalogue Coverage:** Budget-constrained searches (`max_budget_lkr`) require linked, fresh (`<= 24h`) Kapruka offers; until Kapruka listings match curated SKUs, budget-filtered queries may return zero matches.
