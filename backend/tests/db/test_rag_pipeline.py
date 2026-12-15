"""PostgreSQL + pgvector integration tests for RAG ingestion and LangChain retrieval."""

from __future__ import annotations

import math
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DEFAULT_ENV_FILE, Settings
from app.db.session import create_engine_from_settings

from app.models.catalog import (
    Manufacturer,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
)
from app.models.knowledge import ProductKnowledgeDocument
from app.models.provenance import ManufacturerSourceDocument, SpecificationProvenance
from app.rag.embeddings import EMBEDDING_DIMENSION, EmbeddingError
from app.rag.ingestion import (
    IngestionError,
    ingest_knowledge_document,
    ingest_verified_catalogue_guidance,
    ingest_verified_catalogue_summaries,
)
from app.rag.retriever import RecoSmartVectorRetriever, RetrievalError


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Provide an isolated transactional AsyncSession on recosmart_test that rolls back."""
    if not DEFAULT_ENV_FILE.exists():
        pytest.skip("backend/.env not configured; skipping PostgreSQL DB tests.")
    settings = Settings()  # type: ignore[call-arg]
    engine = create_engine_from_settings(settings, database_name=settings.POSTGRES_TEST_DB)
    try:
        async with engine.connect() as conn:
            trans = await conn.begin()
            session = AsyncSession(bind=conn, expire_on_commit=False)
            try:
                yield session
            finally:
                await session.close()
                await trans.rollback()
    finally:
        await engine.dispose()


class _KeywordEmbeddingProvider:
    """Deterministic 384-dim test embedder mapping domain keywords to orthogonal axes."""

    def _encode(self, text: str) -> list[float]:
        lowered = text.lower()
        vec = [0.0] * EMBEDDING_DIMENSION
        if "gaming" in lowered or "rtx" in lowered or "gpu" in lowered:
            vec[0] += 1.0
        if "business" in lowered or "thinkpad" in lowered or "office" in lowered:
            vec[1] += 1.0
        if "ultrabook" in lowered or "lightweight" in lowered or "portable" in lowered:
            vec[2] += 1.0
        if sum(vec) == 0.0:
            vec[3] = 1.0
        norm = math.sqrt(sum(x * x for x in vec))
        return [x / norm for x in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._encode(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._encode(text)


class _BrokenEmbeddingProvider:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise EmbeddingError("Simulated embedding failure")

    def embed_query(self, text: str) -> list[float]:
        raise EmbeddingError("Simulated embedding failure")


async def _seed_test_config(
    db_session: AsyncSession,
    *,
    mfg_name: str,
    family_name: str,
    canonical_name: str,
    sku: str,
    status: str = "verified",
    verified_fields: list[str] | None = None,
) -> tuple[ProductConfiguration, ManufacturerSourceDocument]:
    mfg = Manufacturer(name=f"{mfg_name}-{uuid.uuid4().hex[:6]}")
    db_session.add(mfg)
    await db_session.flush()

    family = ProductFamily(manufacturer_id=mfg.id, family_name=family_name)
    db_session.add(family)
    await db_session.flush()

    config = ProductConfiguration(
        manufacturer_id=mfg.id,
        family_id=family.id,
        canonical_name=canonical_name,
        manufacturer_sku=sku,
        identifier_type="sku",
    )
    db_session.add(config)
    await db_session.flush()

    spec = ProductSpecification(
        configuration_id=config.id,
        cpu_brand="Intel",
        cpu_model="Core i7-13620H",
        ram_gb=16,
        storage_gb=512,
        display_size_in=15.6,
        display_resolution="1920x1080",
    )
    db_session.add(spec)

    src = ManufacturerSourceDocument(
        manufacturer_id=mfg.id,
        document_title=f"{canonical_name} Official Spec Sheet",
        source_type="official_spec_pdf",
        document_scope="exact_sku",
        source_url=f"https://example.com/official/{sku}",
        retrieved_at=datetime.now(timezone.utc),
    )
    db_session.add(src)
    await db_session.flush()

    fields = (
        verified_fields
        if verified_fields is not None
        else [
            "cpu_brand",
            "cpu_model",
            "ram_gb",
            "storage_gb",
            "display_size_in",
            "display_resolution",
        ]
    )
    prov = SpecificationProvenance(
        configuration_id=config.id,
        manufacturer_id=mfg.id,
        source_document_id=src.id,
        verification_status=status,
        verified_fields_json=fields,
        conflicting_fields_json=[],
        verified_by="test_suite",
        verified_at=datetime.now(timezone.utc),
    )
    db_session.add(prov)
    await db_session.flush()
    return config, src


@pytest.mark.asyncio
async def test_ingest_idempotent_and_vector_persistence(
    db_session: AsyncSession,
) -> None:
    config, src = await _seed_test_config(
        db_session,
        mfg_name="Lenovo",
        family_name="ThinkPad",
        canonical_name="ThinkPad Business Pro",
        sku=f"SKU-{uuid.uuid4().hex[:6]}",
    )
    embedder = _KeywordEmbeddingProvider()

    doc1, created1 = await ingest_knowledge_document(
        db_session,
        configuration_id=config.id,
        doc_type="use_case_notes",
        content="Reliable business office laptop.",
        embedding_provider=embedder,
        source_document_id=src.id,
    )
    assert created1 is True
    assert doc1.embedding is not None
    assert len(doc1.embedding) == 384

    # Re-ingest same (configuration_id, doc_type) must update in place without duplicates
    doc2, created2 = await ingest_knowledge_document(
        db_session,
        configuration_id=config.id,
        doc_type="use_case_notes",
        content="Updated business office laptop notes.",
        embedding_provider=embedder,
        source_document_id=src.id,
    )
    assert created2 is False
    assert doc2.id == doc1.id
    assert doc2.content == "Updated business office laptop notes."

    count = (
        await db_session.execute(
            select(func.count())
            .select_from(ProductKnowledgeDocument)
            .where(
                ProductKnowledgeDocument.configuration_id == config.id,
                ProductKnowledgeDocument.doc_type == "use_case_notes",
            )
        )
    ).scalar_one()
    assert count == 1


@pytest.mark.asyncio
async def test_langchain_retriever_similarity_filters_and_provenance(
    db_session: AsyncSession,
) -> None:
    gaming_cfg, gaming_src = await _seed_test_config(
        db_session,
        mfg_name="ASUS",
        family_name="TUF Gaming",
        canonical_name="ASUS TUF Gaming F15",
        sku=f"ASUS-{uuid.uuid4().hex[:6]}",
    )
    business_cfg, biz_src = await _seed_test_config(
        db_session,
        mfg_name="HP",
        family_name="ProBook",
        canonical_name="HP ProBook 450",
        sku=f"HP-{uuid.uuid4().hex[:6]}",
        status="partial",
        verified_fields=["cpu_brand", "ram_gb"],
    )
    unverified_cfg, _ = await _seed_test_config(
        db_session,
        mfg_name="Acer",
        family_name="Aspire",
        canonical_name="Acer Aspire Unverified",
        sku=f"ACER-{uuid.uuid4().hex[:6]}",
        status="unverified",
        verified_fields=[],
    )
    embedder = _KeywordEmbeddingProvider()

    await ingest_knowledge_document(
        db_session,
        configuration_id=gaming_cfg.id,
        doc_type="use_case_notes",
        content="Dedicated RTX GPU gaming laptop for 3D rendering.",
        embedding_provider=embedder,
        source_document_id=gaming_src.id,
    )
    await ingest_knowledge_document(
        db_session,
        configuration_id=business_cfg.id,
        doc_type="use_case_notes",
        content="ThinkPad-class business office laptop.",
        embedding_provider=embedder,
        source_document_id=biz_src.id,
    )

    # Unverified configuration must be rejected from ingestion
    with pytest.raises(IngestionError, match="unverified"):
        await ingest_knowledge_document(
            db_session,
            configuration_id=unverified_cfg.id,
            doc_type="use_case_notes",
            content="Should not be ingested.",
            embedding_provider=embedder,
        )

    retriever = RecoSmartVectorRetriever(
        session=db_session,
        embedding_provider=embedder,
        top_k=5,
        configuration_ids=[gaming_cfg.id, business_cfg.id],
    )
    docs = await retriever.ainvoke("Need a gaming laptop with RTX GPU")
    assert len(docs) == 2
    assert docs[0].metadata["canonical_name"] == "ASUS TUF Gaming F15"
    assert docs[0].metadata["verification_status"] == "verified"
    assert docs[0].metadata["is_partial"] is False
    assert docs[0].metadata["source_url"] == gaming_src.source_url
    assert docs[0].metadata["cosine_distance"] < docs[1].metadata["cosine_distance"]

    # Partial configuration must preserve partial provenance flag
    partial_retriever = RecoSmartVectorRetriever(
        session=db_session,
        embedding_provider=embedder,
        top_k=5,
        configuration_ids=[business_cfg.id],
        doc_types=["use_case_notes"],
    )
    biz_docs = await partial_retriever.ainvoke("business office laptop")
    assert len(biz_docs) == 1
    assert biz_docs[0].metadata["verification_status"] == "partial"
    assert biz_docs[0].metadata["is_partial"] is True


@pytest.mark.asyncio
async def test_ingest_verified_catalogue_and_failure_handling(
    db_session: AsyncSession,
) -> None:
    cfg, _ = await _seed_test_config(
        db_session,
        mfg_name="Dell",
        family_name="Latitude",
        canonical_name="Dell Latitude 5440",
        sku=f"DELL-{uuid.uuid4().hex[:6]}",
    )
    embedder = _KeywordEmbeddingProvider()

    report1 = await ingest_verified_catalogue_summaries(db_session, embedder)
    assert report1.inserted >= 1
    report2 = await ingest_verified_catalogue_summaries(db_session, embedder)
    assert report2.inserted == 0
    assert report2.updated >= 1

    with pytest.raises(IngestionError, match="Unsupported doc_type"):
        await ingest_knowledge_document(
            db_session,
            configuration_id=cfg.id,
            doc_type="invalid_type",
            content="Invalid type test",
            embedding_provider=embedder,
        )

    broken_retriever = RecoSmartVectorRetriever(
        session=db_session,
        embedding_provider=_BrokenEmbeddingProvider(),
    )
    with pytest.raises(RetrievalError, match="Failed to embed query"):
        await broken_retriever.ainvoke("laptop")

    with pytest.raises(RetrievalError, match="empty"):
        await RecoSmartVectorRetriever(
            session=db_session,
            embedding_provider=embedder,
        ).ainvoke("   ")


@pytest.mark.asyncio
async def test_ingest_verified_catalogue_guidance_excludes_partial_and_is_idempotent(
    db_session: AsyncSession,
) -> None:
    verified_cfg, verified_src = await _seed_test_config(
        db_session,
        mfg_name="Lenovo",
        family_name="LOQ",
        canonical_name="Lenovo LOQ 15IAX9",
        sku=f"LOQ-{uuid.uuid4().hex[:6]}",
        status="verified",
    )
    partial_cfg, _ = await _seed_test_config(
        db_session,
        mfg_name="HP",
        family_name="EliteBook",
        canonical_name="HP EliteBook 840 G10 Partial",
        sku=f"ELITE-{uuid.uuid4().hex[:6]}",
        status="partial",
        verified_fields=["cpu_brand", "ram_gb"],
    )
    embedder = _KeywordEmbeddingProvider()

    # Seed spec_summary first to confirm guidance ingestion preserves existing spec_summary rows.
    await ingest_verified_catalogue_summaries(db_session, embedder)

    report1 = await ingest_verified_catalogue_guidance(db_session, embedder)
    assert report1.inserted >= 2
    assert report1.skipped_ineligible >= 1

    verified_docs = (
        await db_session.execute(
            select(ProductKnowledgeDocument)
            .where(ProductKnowledgeDocument.configuration_id == verified_cfg.id)
            .order_by(ProductKnowledgeDocument.doc_type)
        )
    ).scalars().all()
    assert [d.doc_type for d in verified_docs] == [
        "spec_summary",
        "tradeoff_notes",
        "use_case_notes",
    ]
    for doc in verified_docs:
        assert doc.source_document_id == verified_src.id
        assert verified_src.source_url in doc.metadata_json["source_urls"]

    partial_docs = (
        await db_session.execute(
            select(ProductKnowledgeDocument).where(
                ProductKnowledgeDocument.configuration_id == partial_cfg.id
            )
        )
    ).scalars().all()
    assert [d.doc_type for d in partial_docs] == ["spec_summary"]

    # Idempotency check
    report2 = await ingest_verified_catalogue_guidance(db_session, embedder)
    assert report2.inserted == 0
    assert report2.updated >= 2

    guidance_retriever = RecoSmartVectorRetriever(
        session=db_session,
        embedding_provider=embedder,
        top_k=5,
        configuration_ids=[verified_cfg.id],
        doc_types=["use_case_notes", "tradeoff_notes"],
    )
    retrieved = await guidance_retriever.ainvoke("gaming and office tradeoffs")
    assert {d.metadata["doc_type"] for d in retrieved} == {
        "use_case_notes",
        "tradeoff_notes",
    }
