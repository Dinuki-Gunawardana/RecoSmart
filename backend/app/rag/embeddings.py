"""Local Sentence Transformers embedding provider compatible with LangChain."""

from __future__ import annotations

from functools import lru_cache
from typing import Protocol, runtime_checkable

from langchain_core.embeddings import Embeddings
from sentence_transformers import SentenceTransformer

EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIMENSION = 384


class EmbeddingError(RuntimeError):
    """Raised when embedding generation fails or returns an invalid dimension."""


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Protocol for 384-dimensional text embedding providers."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Generate 384-dimensional embeddings for multiple documents."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """Generate a 384-dimensional embedding for a single query."""
        ...


def _validate_vector(vector: list[float]) -> list[float]:
    if len(vector) != EMBEDDING_DIMENSION:
        raise EmbeddingError(
            f"Expected {EMBEDDING_DIMENSION}-dimensional embedding, got {len(vector)}."
        )
    return [float(x) for x in vector]


@lru_cache(maxsize=1)
def _load_sentence_transformer(model_name: str = EMBEDDING_MODEL_NAME) -> SentenceTransformer:
    """Load and cache the local CPU SentenceTransformer model."""
    return SentenceTransformer(model_name, device="cpu")


class SentenceTransformerEmbeddingProvider(Embeddings):
    """LangChain-compatible CPU embedding provider using all-MiniLM-L6-v2."""

    def __init__(self, model_name: str = EMBEDDING_MODEL_NAME) -> None:
        self.model_name = model_name

    def _get_model(self) -> SentenceTransformer:
        try:
            model = _load_sentence_transformer(self.model_name)
        except Exception as exc:  # pragma: no cover - defensive runtime guard
            raise EmbeddingError(
                f"Failed to load embedding model '{self.model_name}'."
            ) from exc
        dim_fn = getattr(model, "get_embedding_dimension", None) or getattr(
            model, "get_sentence_embedding_dimension", None
        )
        if dim_fn is not None and dim_fn() != EMBEDDING_DIMENSION:
            raise EmbeddingError(
                f"Model '{self.model_name}' reports dimension {dim_fn()}, "
                f"expected {EMBEDDING_DIMENSION}."
            )
        return model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed a non-empty list of document texts on CPU."""
        if not texts:
            return []
        cleaned = [t.strip() for t in texts]
        if any(not t for t in cleaned):
            raise EmbeddingError("Cannot embed empty document text.")
        model = self._get_model()
        vectors = model.encode(cleaned, normalize_embeddings=True)
        return [_validate_vector(row.tolist()) for row in vectors]

    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string on CPU."""
        cleaned = text.strip()
        if not cleaned:
            raise EmbeddingError("Cannot embed empty query text.")
        return self.embed_documents([cleaned])[0]
