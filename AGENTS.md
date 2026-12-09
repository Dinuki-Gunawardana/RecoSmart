# AGENTS.md — Persistent Project Instructions for RecoSmart

This file defines mandatory engineering, architectural, data-governance, and workflow rules for **RecoSmart** (*Agentic AI-Powered Product Discovery and Decision Assistant*). All AI agents and contributors must follow these instructions on every task.

---

## 1. Architecture & Technology Stack Integrity

- **Follow the agreed RecoSmart architecture and project scope:**
  - **Target Domain:** Conversational product discovery and decision support for laptops and related computer hardware, initially targeting **Sri Lanka**.
  - **Agreed Stack:** Python + FastAPI (backend), React + Vite + TypeScript (frontend), PostgreSQL + `pgvector` (database & vector store), LangChain + LangGraph (agent orchestration), RAG with local Sentence Transformers embeddings, and an LLM with tool-calling capabilities.
- **Do not independently replace or remove selected technologies.** Any proposed change to core frameworks, databases, or libraries must be discussed and approved by the user first.
- **Do not introduce unnecessary dependencies.** Keep the dependency footprint minimal, justified, and aligned with the project's needs.
- **Prefer free and locally runnable tools and services** wherever possible (e.g., local PostgreSQL + `pgvector`, local Sentence Transformers embeddings).

---

## 2. Incremental Development & Workflow Discipline

- **Use small, manageable implementation steps.**
- **Do not implement multiple major phases in one task.** Focus strictly on the scope of the current request and avoid rushing ahead.
- **Inspect existing code before modifying it.** Always read relevant files and understand current project structure before proposing or applying edits.
- **Explain the purpose of important technical decisions** (e.g., schema design, library choices, architectural trade-offs) clearly to the user.
- **Keep the user informed about changes and explain commands before executing important Git operations** (such as commits, pushes, branch changes, rebases, or remote modifications). Do not commit or push without explicit user approval.

---

## 3. Code Quality & Testing Standards

- **Use clean, maintainable, modular code** with clear separation of concerns, consistent typing, and concise documentation.
- **Write appropriate tests and run them before considering a task complete.** Verify behavior with automated tests (e.g., `pytest` for backend, appropriate frontend test runners) and report only directly observed results.

---

## 4. Security & Secrets Hygiene

- **Never commit API keys, passwords, tokens, or other secrets.**
- Keep all sensitive configuration in `.env` files (which must remain git-ignored) and provide non-secret placeholders in `.env.example` for version control.

---

## 5. Data Integrity, Provenance & Ethical Acquisition

- **Do not invent product specifications, retailer prices, or availability.** All hardware attributes, prices, and stock statuses must come strictly from verified stored records or retrieved documentation.
- **Preserve source provenance and data freshness.** Every product record and price/availability entry must retain its source attribution and last-updated/verified timestamp.
- **Use only approved data-acquisition methods:**
  - Official APIs
  - Authorised retailer-provided feeds or CSV files
  - Retailer dashboards or merchant portals
  - Human-reviewed official manufacturer documentation
- **Do not scrape retailer websites or bypass access restrictions.** Never write scrapers, crawlers, or workarounds to extract data from unauthorized web pages.
