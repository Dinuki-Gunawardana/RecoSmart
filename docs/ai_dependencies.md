# RecoSmart — Stage 5 AI & Vector Dependencies

This document records the official Python AI/RAG dependencies installed for **Stage 5 (RAG and Agentic AI Foundation)** in `backend/.venv` (`Python 3.11.8`).

## 1. Installed Core AI Packages

| Package | Installed Version | License | Official Source / Index |
|---|---|---|---|
| `torch` | `2.9.1+cpu` | `BSD-3-Clause` | Official PyTorch CPU index (`https://download.pytorch.org/whl/cpu`) |
| `sentence-transformers` | `6.3.0` | `Apache-2.0` | Official PyPI (`https://pypi.org/simple`) |
| `langchain` | `1.5.3` | `MIT` | Official PyPI (`https://pypi.org/simple`) |
| `langgraph` | `1.3.1` | `MIT` | Official PyPI (`https://pypi.org/simple`) |
| `pgvector` | `0.5.1` | `MIT` | Official PyPI (`https://pypi.org/simple`) |

All transitive dependencies are pinned in [`backend/requirements-lock.txt`](../backend/requirements-lock.txt).

## 2. Installation Notes (CPU-Only & Local Cache)

- **CPU-only PyTorch:** Always install `torch` from `https://download.pytorch.org/whl/cpu` **before** installing `sentence-transformers` so `pip` does not pull CUDA wheels.
- **Secondary-drive caches:** See [`docs/local_storage.md`](local_storage.md) for redirecting `PIP_CACHE_DIR`, `HF_HOME`, `HUGGINGFACE_HUB_CACHE`, `TORCH_HOME`, and temporary `TEMP`/`TMP` off the system drive.
- **Deferred items:** Ollama, LLM model downloads, and the PostgreSQL server-side `pgvector` C extension (`CREATE EXTENSION vector`) are **not** installed in this task.
