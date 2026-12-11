"""RecoSmart RAG package: local embeddings, curated ingestion, and pgvector retrieval."""

from app.rag.embeddings import (
    EMBEDDING_DIMENSION,
    EMBEDDING_MODEL_NAME,
    EmbeddingError,
    SentenceTransformerEmbeddingProvider,
)
from app.rag.ingestion import (
    IngestionError,
    IngestionReport,
    build_verified_spec_summary,
    ingest_knowledge_document,
    ingest_verified_catalogue_summaries,
)
from app.rag.retriever import (
    RecoSmartVectorRetriever,
    RetrievalError,
    RetrievedKnowledgeItem,
)

__all__ = [
    "EMBEDDING_DIMENSION",
    "EMBEDDING_MODEL_NAME",
    "EmbeddingError",
    "IngestionError",
    "IngestionReport",
    "RecoSmartVectorRetriever",
    "RetrievalError",
    "RetrievedKnowledgeItem",
    "SentenceTransformerEmbeddingProvider",
    "build_verified_spec_summary",
    "ingest_knowledge_document",
    "ingest_verified_catalogue_summaries",
]
