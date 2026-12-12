"""PostgreSQL + FastAPI integration tests for Stage 6 Task 2 conversational endpoints."""

from __future__ import annotations

import math
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DEFAULT_ENV_FILE, Settings
from app.db.session import create_engine_from_settings, get_db
from app.main import create_app
from app.models.catalog import (
    Manufacturer,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
)
from app.models.conversation import ConversationTurn
from app.models.knowledge import ProductKnowledgeDocument
from app.models.provenance import ManufacturerSourceDocument, SpecificationProvenance
from app.models.retailer import PriceObservation, RetailerListing, SyncLog
from app.rag.embeddings import EMBEDDING_DIMENSION
from app.rag.ingestion import ingest_knowledge_document


class _KeywordEmbeddingProvider:
    def _encode(self, text: str) -> list[float]:
        lowered = text.lower()
        vec = [0.0] * EMBEDDING_DIMENSION
        if "gaming" in lowered or "rtx" in lowered:
            vec[0] += 1.0
        if "business" in lowered or "office" in lowered or "intel" in lowered:
            vec[1] += 1.0
        if sum(vec) == 0.0:
            vec[2] = 1.0
        norm = math.sqrt(sum(x * x for x in vec))
        return [x / norm for x in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._encode(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._encode(text)


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    if not DEFAULT_ENV_FILE.exists():
        pytest.skip("backend/.env not configured; skipping PostgreSQL DB tests.")
    settings = Settings()  # type: ignore[call-arg]
    engine = create_engine_from_settings(settings, database_name=settings.POSTGRES_TEST_DB)
    try:
        async with engine.connect() as conn:
            trans = await conn.begin()
            session = AsyncSession(
                bind=conn,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                await session.close()
                await trans.rollback()
    finally:
        await engine.dispose()


async def _seed_sample_laptop(
    db_session: AsyncSession,
    embedder: _KeywordEmbeddingProvider,
) -> ProductConfiguration:
    now = datetime.now(timezone.utc)
    sync_log = SyncLog(
        source="kapruka_mcp",
        trigger_type="manual",
        started_at=now,
        finished_at=now,
        status="success",
        requests_made=1,
        listings_checked=1,
        observations_recorded=1,
    )
    db_session.add(sync_log)
    await db_session.flush()

    mfg = Manufacturer(name=f"Lenovo-{uuid.uuid4().hex[:6]}")
    db_session.add(mfg)
    await db_session.flush()
    fam = ProductFamily(manufacturer_id=mfg.id, family_name="ThinkPad E14")
    db_session.add(fam)
    await db_session.flush()
    cfg = ProductConfiguration(
        manufacturer_id=mfg.id,
        family_id=fam.id,
        canonical_name="Lenovo ThinkPad E14 Gen 5",
        manufacturer_sku=f"21JK-{uuid.uuid4().hex[:6]}",
        identifier_type="mtm",
    )
    db_session.add(cfg)
    await db_session.flush()
    db_session.add(
        ProductSpecification(
            configuration_id=cfg.id,
            cpu_brand="Intel",
            cpu_model="Core i7-1355U",
            ram_gb=16,
            storage_gb=512,
            display_size_in=14.0,
            display_resolution="1920x1080",
        )
    )
    src = ManufacturerSourceDocument(
        manufacturer_id=mfg.id,
        document_title="ThinkPad E14 Gen 5 PSREF",
        source_type="official_psref",
        document_scope="exact_sku",
        source_url=f"https://psref.lenovo.com/Detail/{cfg.manufacturer_sku}",
        retrieved_at=now,
    )
    db_session.add(src)
    await db_session.flush()
    db_session.add(
        SpecificationProvenance(
            configuration_id=cfg.id,
            manufacturer_id=mfg.id,
            source_document_id=src.id,
            verification_status="verified",
            verified_fields_json=[
                "cpu_brand",
                "cpu_model",
                "ram_gb",
                "storage_gb",
                "display_size_in",
                "display_resolution",
            ],
            conflicting_fields_json=[],
            verified_by="test_suite",
            verified_at=now,
        )
    )
    lst = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-{uuid.uuid4().hex[:8]}",
        configuration_id=cfg.id,
        match_status="matched_verified",
        listing_title="Lenovo ThinkPad E14 Gen 5 i7 16GB",
        product_url=f"https://www.kapruka.com/buyonline/{cfg.manufacturer_sku}",
        last_seen_at=now,
    )
    db_session.add(lst)
    await db_session.flush()
    db_session.add(
        PriceObservation(
            listing_id=lst.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("295000.00"),
            currency="LKR",
            availability_status="in_stock",
            observed_at=now,
        )
    )
    await db_session.flush()
    await ingest_knowledge_document(
        db_session,
        configuration_id=cfg.id,
        doc_type="use_case_notes",
        content="Intel business laptop with 16GB RAM.",
        embedding_provider=embedder,
        source_document_id=src.id,
    )
    return cfg


@pytest.mark.asyncio
async def test_conversational_rest_endpoints_lifecycle(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    cfg = await _seed_sample_laptop(db_session, embedder)

    app = create_app()
    app.state.embedding_provider = embedder
    app.state.chat_model = None

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Create two conversations
        c1_resp = await client.post("/api/v1/assistant/conversations")
        assert c1_resp.status_code == 201
        c1 = c1_resp.json()
        assert c1["turn_count"] == 0
        assert c1["pending_clarification"] is False
        c1_id = c1["id"]

        c2_resp = await client.post("/api/v1/assistant/conversations")
        assert c2_resp.status_code == 201
        c2_id = c2_resp.json()["id"]
        assert c2_id != c1_id

        # 2. Send a message to c1 with request_id
        m1_resp = await client.post(
            f"/api/v1/assistant/conversations/{c1_id}/messages",
            json={
                "message": "Show me Intel laptops with 16GB RAM under LKR 310,000",
                "request_id": "msg-1",
            },
        )
        assert m1_resp.status_code == 200
        m1 = m1_resp.json()
        assert m1["conversation_id"] == c1_id
        assert m1["response_mode"] == "deterministic_fallback"
        assert str(cfg.id) in {r["configuration_id"] for r in m1["recommendations"]}

        # 3. Idempotent retry with same request_id must return consistent response & no duplicate turns
        m1_retry = await client.post(
            f"/api/v1/assistant/conversations/{c1_id}/messages",
            json={
                "message": "Show me Intel laptops with 16GB RAM under LKR 310,000",
                "request_id": "msg-1",
            },
        )
        assert m1_retry.status_code == 200
        assert m1_retry.json()["answer"] == m1["answer"]

        # 4. Retrieve conversation history (chronological order, 2 turns)
        hist_resp = await client.get(f"/api/v1/assistant/conversations/{c1_id}")
        assert hist_resp.status_code == 200
        hist = hist_resp.json()
        assert hist["id"] == c1_id
        assert [t["turn_index"] for t in hist["turns"]] == [0, 1]
        assert [t["role"] for t in hist["turns"]] == ["user", "assistant"]

        # 5. Isolation: c2 remains empty
        hist2 = (await client.get(f"/api/v1/assistant/conversations/{c2_id}")).json()
        assert hist2["turns"] == []

        # 6. List conversations & pagination (no message contents exposed)
        list_resp = await client.get("/api/v1/assistant/conversations?limit=1&offset=0")
        assert list_resp.status_code == 200
        listed = list_resp.json()
        assert listed["total"] >= 2
        assert listed["limit"] == 1
        assert len(listed["items"]) == 1
        assert "turns" not in listed["items"][0]

        # Pagination validation
        assert (await client.get("/api/v1/assistant/conversations?limit=0")).status_code == 422
        assert (await client.get("/api/v1/assistant/conversations?limit=101")).status_code == 422
        assert (await client.get("/api/v1/assistant/conversations?offset=-1")).status_code == 422

        # 7. Delete c1 and confirm catalogue data is untouched
        cfg_before = (
            await db_session.execute(select(func.count()).select_from(ProductConfiguration))
        ).scalar_one()
        kd_before = (
            await db_session.execute(select(func.count()).select_from(ProductKnowledgeDocument))
        ).scalar_one()

        del_resp = await client.delete(f"/api/v1/assistant/conversations/{c1_id}")
        assert del_resp.status_code == 204
        assert (await client.get(f"/api/v1/assistant/conversations/{c1_id}")).status_code == 404

        cfg_after = (
            await db_session.execute(select(func.count()).select_from(ProductConfiguration))
        ).scalar_one()
        kd_after = (
            await db_session.execute(select(func.count()).select_from(ProductKnowledgeDocument))
        ).scalar_one()
        assert cfg_after == cfg_before
        assert kd_after == kd_before

        # 8. Invalid & missing conversation IDs
        assert (await client.get("/api/v1/assistant/conversations/not-a-uuid")).status_code == 422
        missing_id = str(uuid.uuid4())
        assert (await client.get(f"/api/v1/assistant/conversations/{missing_id}")).status_code == 404
        assert (
            await client.post(
                f"/api/v1/assistant/conversations/{missing_id}/messages",
                json={"message": "Intel laptop"},
            )
        ).status_code == 404
        assert (await client.delete(f"/api/v1/assistant/conversations/{missing_id}")).status_code == 404

        # 9. Backward compatibility of /api/v1/assistant/recommend
        compat_resp = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Intel laptop with 16GB RAM under LKR 310,000"},
        )
        assert compat_resp.status_code == 200
        assert compat_resp.json()["conversation_id"] is not None


@pytest.mark.asyncio
async def test_conversational_endpoints_error_handling_and_no_partial_turns(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    await _seed_sample_laptop(db_session, embedder)

    app = create_app()
    app.state.embedding_provider = embedder
    app.state.chat_model = None

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        c_id = (await client.post("/api/v1/assistant/conversations")).json()["id"]

        # Simulate agent failure during message execution -> 500 and zero partial turns
        class _FailingEmbedder:
            def embed_documents(self, texts: list[str]) -> list[list[float]]:
                raise RuntimeError("boom")

            def embed_query(self, text: str) -> list[float]:
                raise RuntimeError("boom")

        app.state.embedding_provider = _FailingEmbedder()
        err_resp = await client.post(
            f"/api/v1/assistant/conversations/{c_id}/messages",
            json={"message": "Intel laptop with 16GB RAM"},
        )
        assert err_resp.status_code == 500
        assert err_resp.json() == {"detail": "Recommendation workflow failed."}

        turn_cnt = (
            await db_session.execute(
                select(func.count())
                .select_from(ConversationTurn)
                .where(ConversationTurn.conversation_id == uuid.UUID(c_id))
            )
        ).scalar_one()
        assert turn_cnt == 0

        # Simulate DB outage -> 503
        class _BrokenSession:
            async def execute(self, *args: Any, **kwargs: Any) -> Any:
                raise OperationalError("SELECT 1", {}, Exception("db down"))

            async def rollback(self) -> None:
                pass

            async def commit(self) -> None:
                pass

        async def override_broken() -> AsyncIterator[Any]:
            yield _BrokenSession()

        app.dependency_overrides[get_db] = override_broken
        assert (await client.get("/api/v1/assistant/conversations")).status_code == 503
        assert (
            await client.post(
                f"/api/v1/assistant/conversations/{c_id}/messages",
                json={"message": "Intel laptop"},
            )
        ).status_code == 503
