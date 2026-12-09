# RecoSmart — Agentic AI-Powered Product Discovery and Decision Assistant

> **Project Status:** Initial Repository Setup / Under Development  
> *Note: This project is currently in its initial setup phase. All application features, backend services, frontend interfaces, and data pipelines described below are **planned** and have not yet been implemented.*

---

## 1. Project Overview

**RecoSmart** is an agentic AI-powered conversational product discovery and decision assistant designed to help users find, compare, and evaluate laptops and related computer hardware based on their specific needs, preferences, and budget.

The initial target market for RecoSmart is **Sri Lanka**, addressing the practical challenges local buyers face when navigating fragmented hardware listings, varying retailer availability, and complex technical specifications.

---

## 2. Problem Statement

Buying a laptop or computer hardware in Sri Lanka often involves sifting through scattered retailer catalogs, inconsistent specification sheets, and rapidly changing local pricing and stock availability. General-purpose chatbots frequently hallucinate specifications, lack up-to-date local pricing, and cannot reliably filter structured hardware constraints or explain real-world trade-offs between competing models.

Users need a trustworthy, grounded assistant that combines structured product filtering with semantic understanding, transparent reasoning, and verifiable data provenance.

---

## 3. Objectives

- **Conversational Discovery:** Enable users to express hardware requirements in natural language (e.g., university coursework, software development, video editing, gaming, battery life, portability, and LKR budget).
- **Grounded & Reliable Recommendations:** Eliminate fabricated specifications, prices, and availability by grounding all responses in verified catalog records and retrieved documentation.
- **Explainable Decision Support:** Present clear comparisons and explicit trade-offs (e.g., CPU/GPU performance vs. battery life, RAM upgradability, display quality, and price-to-performance).
- **Provenance & Freshness Transparency:** Track and surface where product data came from and when it was last updated.
- **Modular, Local-First Architecture:** Build a clean, maintainable academic and portfolio-quality system using free and locally runnable tools wherever possible.

---

## 4. Planned Features

The following capabilities are planned for development:

- **Agentic Conversational Workflow:** Multi-step reasoning, requirement clarification, and tool orchestration powered by LangGraph and an LLM with tool-calling capabilities.
- **Hybrid Retrieval (Structured + Semantic):**
  - Structured SQL filtering (budget, brand, CPU, RAM, storage, GPU, display, availability).
  - Semantic vector search via Retrieval-Augmented Generation (RAG) using `pgvector` and local Sentence Transformers embeddings.
- **Side-by-Side Product Comparison:** Structured comparison of candidate laptops highlighting strengths, limitations, and trade-offs tailored to the user's use case.
- **Explainable Recommendations:** Clear rationale linking user constraints to hardware specifications.
- **Data Provenance & Freshness Tracking:** Metadata tracking source type, retailer/manufacturer attribution, and last-verified timestamps on product records.

---

## 5. Planned Technology Stack

| Layer | Planned Technologies |
| :--- | :--- |
| **Backend & API** | Python, FastAPI |
| **AI & Agent Orchestration** | LangChain, LangGraph, LLM with tool-calling |
| **Embeddings & RAG** | Sentence Transformers (local embeddings), PostgreSQL + `pgvector` |
| **Database** | PostgreSQL |
| **Frontend** | React, Vite, TypeScript |

---

## 6. High-Level Architecture Overview (Planned)

1. **Frontend (React + Vite + TypeScript):** Chat interface, structured filter controls, product comparison views, and provenance/freshness indicators.
2. **Backend API (FastAPI):** REST/streaming endpoints handling user sessions, validation, and orchestration requests.
3. **Agent Layer (LangGraph + LangChain):** Stateful agent graph that interprets user intent, asks clarifying questions when needed, invokes structured query tools and RAG retrieval tools, and synthesizes explainable comparisons.
4. **Data & Vector Layer (PostgreSQL + `pgvector`):** Stores normalized hardware catalog records, pricing/availability snapshots with provenance metadata, and Sentence Transformers vector embeddings for semantic search.
5. **Ingestion & Normalization Pipeline:** Validates and ingests approved product feeds and manufacturer documentation into PostgreSQL while preserving source attribution and timestamps.

---

## 7. Data-Source Approach

RecoSmart is committed to ethical, accurate, and compliant data acquisition. Product data will **only** be sourced through approved channels:

- **Official APIs** provided by retailers or hardware platforms.
- **Authorised retailer-provided feeds or CSV files.**
- **Retailer dashboards or merchant portals** where access is permitted.
- **Human-reviewed official manufacturer documentation** for verified hardware specifications.

Unauthorized web scraping of retailer websites or bypassing access restrictions is strictly out of scope. Every product record will maintain source provenance and freshness metadata so users know how current the information is.

---

## 8. Planned Development Roadmap

1. **Phase 1 — Repository & Project Foundation** *(Current Phase)*
   - Initialize Git repository and remote connection.
   - Establish `.gitignore`, `README.md`, and `AGENTS.md` project guidelines.
2. **Phase 2 — Database Schema & Provenance Model**
   - Design PostgreSQL + `pgvector` schema for products, specifications, retailer listings, and provenance/freshness tracking.
3. **Phase 3 — Data Ingestion & Local Embeddings**
   - Build validation and ingestion pipelines for approved feeds/CSV data and generate local embeddings with Sentence Transformers.
4. **Phase 4 — Backend API & Agentic RAG Pipeline**
   - Implement FastAPI service, structured filtering tools, vector retrieval tools, and LangGraph conversational agent.
5. **Phase 5 — Frontend Interface**
   - Build the React + Vite + TypeScript conversational UI, comparison views, and provenance badges.
6. **Phase 6 — Testing, Evaluation & Refinement**
   - Expand automated unit/integration tests and evaluate recommendation quality, grounding, and explainability.

---

## 9. Current Repository Status

- [x] Local Git repository initialized (`main` branch)
- [x] GitHub remote (`origin`) configured
- [x] `.gitignore` created
- [x] Initial `README.md` created
- [x] Persistent agent instructions (`AGENTS.md`) created
- [ ] Backend, frontend, database, and AI agent implementation (not yet started)
