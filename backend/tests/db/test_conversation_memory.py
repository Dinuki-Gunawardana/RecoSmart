"""PostgreSQL + FastAPI integration tests for persistent multi-turn conversations."""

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
    """Provide an isolated transactional AsyncSession on recosmart_test."""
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


async def _seed_two_laptops(
    db_session: AsyncSession,
    embedder: _KeywordEmbeddingProvider,
) -> tuple[ProductConfiguration, ProductConfiguration, SpecificationProvenance]:
    now = datetime.now(timezone.utc)
    sync_log = SyncLog(
        source="kapruka_mcp",
        trigger_type="manual",
        started_at=now,
        finished_at=now,
        status="success",
        requests_made=1,
        listings_checked=2,
        observations_recorded=2,
    )
    db_session.add(sync_log)
    await db_session.flush()

    async def _add_laptop(
        mfg_prefix: str,
        name: str,
        ram_gb: int,
        price: str,
        notes: str,
    ) -> tuple[ProductConfiguration, SpecificationProvenance]:
        mfg = Manufacturer(name=f"{mfg_prefix}-{uuid.uuid4().hex[:6]}")
        db_session.add(mfg)
        await db_session.flush()
        fam = ProductFamily(manufacturer_id=mfg.id, family_name=name)
        db_session.add(fam)
        await db_session.flush()
        cfg = ProductConfiguration(
            manufacturer_id=mfg.id,
            family_id=fam.id,
            canonical_name=name,
            manufacturer_sku=f"SKU-{uuid.uuid4().hex[:6]}",
            identifier_type="sku",
        )
        db_session.add(cfg)
        await db_session.flush()
        db_session.add(
            ProductSpecification(
                configuration_id=cfg.id,
                cpu_brand="Intel",
                cpu_model="Core i5-1335U",
                ram_gb=ram_gb,
                storage_gb=512,
                display_size_in=15.6,
                display_resolution="1920x1080",
            )
        )
        src = ManufacturerSourceDocument(
            manufacturer_id=mfg.id,
            document_title=f"{name} Official Spec",
            source_type="official_spec_pdf",
            document_scope="exact_sku",
            source_url=f"https://example.com/{cfg.manufacturer_sku}",
            retrieved_at=now,
        )
        db_session.add(src)
        await db_session.flush()
        prov = SpecificationProvenance(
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
        db_session.add(prov)
        lst = RetailerListing(
            retailer_name="kapruka",
            external_product_id=f"KAP-{uuid.uuid4().hex[:8]}",
            configuration_id=cfg.id,
            match_status="matched_verified",
            listing_title=name,
            product_url=f"https://www.kapruka.com/buyonline/{cfg.manufacturer_sku}",
            last_seen_at=now,
        )
        db_session.add(lst)
        await db_session.flush()
        db_session.add(
            PriceObservation(
                listing_id=lst.id,
                sync_log_id=sync_log.id,
                price_amount=Decimal(price),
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
            content=notes,
            embedding_provider=embedder,
            source_document_id=src.id,
        )
        return cfg, prov

    cfg1, _ = await _add_laptop(
        "Lenovo", "Lenovo Business 8GB", 8, "240000.00", "Intel business office laptop 8GB RAM."
    )
    cfg2, prov2 = await _add_laptop(
        "ASUS", "ASUS Pro 16GB", 16, "275000.00", "Intel business laptop with 16GB RAM."
    )
    return cfg1, cfg2, prov2


@pytest.mark.asyncio
async def test_multi_turn_conversation_memory_and_isolation(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    cfg1, cfg2, _ = await _seed_two_laptops(db_session, embedder)

    app = create_app()
    app.state.embedding_provider = embedder
    app.state.chat_model = None

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Turn 1: Create new conversation under LKR 250,000 (only 8GB Lenovo qualifies)
        r1 = await client.post(
            "/api/v1/assistant/recommend",
            json={
                "query": "Show me Intel laptops under LKR 250,000",
                "request_id": "req-1",
            },
        )
        assert r1.status_code == 200
        b1 = r1.json()
        conv_id = b1["conversation_id"]
        assert conv_id is not None
        b1_ids = {r["configuration_id"] for r in b1["recommendations"]}
        assert str(cfg1.id) in b1_ids
        assert str(cfg2.id) not in b1_ids

        # Retry with same request_id must not create duplicate turns
        r1_retry = await client.post(
            "/api/v1/assistant/recommend",
            json={
                "query": "Show me Intel laptops under LKR 250,000",
                "conversation_id": conv_id,
                "request_id": "req-1",
            },
        )
        assert r1_retry.status_code == 200
        turn_cnt = (
            await db_session.execute(
                select(func.count())
                .select_from(ConversationTurn)
                .where(ConversationTurn.conversation_id == uuid.UUID(conv_id))
            )
        ).scalar_one()
        assert turn_cnt == 2

        # Turn 2: Increase budget to LKR 280,000 — preserves Intel constraint, now returns both
        r2 = await client.post(
            "/api/v1/assistant/recommend",
            json={
                "query": "Increase my budget to LKR 280,000",
                "conversation_id": conv_id,
            },
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["constraints"]["max_budget_lkr"] == 280000.0
        assert b2["constraints"]["cpu_brand"] == "Intel"
        b2_ids = {r["configuration_id"] for r in b2["recommendations"]}
        assert {str(cfg1.id), str(cfg2.id)} <= b2_ids
        expected_first_two = [r["configuration_id"] for r in b2["recommendations"][:2]]

        # Turn 3: Product reference resolution ("Which one has better RAM?" / "Compare the first two")
        r3 = await client.post(
            "/api/v1/assistant/recommend",
            json={
                "query": "Compare the first two — which one has better RAM?",
                "conversation_id": conv_id,
            },
        )
        assert r3.status_code == 200
        b3 = r3.json()
        assert b3["comparison"] is not None
        compared_ids = [c["configuration_id"] for c in b3["comparison"]["configurations"]]
        assert compared_ids == expected_first_two

        # Conversation B must be completely isolated from Conversation A
        r_b = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Recommend a laptop"},
        )
        assert r_b.status_code == 200
        b_other = r_b.json()
        assert b_other["conversation_id"] != conv_id
        assert b_other["needs_clarification"] is True
        assert b_other["constraints"]["max_budget_lkr"] is None

        # Clarification follow-up on Conversation B resolves into real recommendation
        r_b2 = await client.post(
            "/api/v1/assistant/recommend",
            json={
                "query": "Under LKR 280,000 with 16GB RAM",
                "conversation_id": b_other["conversation_id"],
            },
        )
        assert r_b2.status_code == 200
        assert r_b2.json()["needs_clarification"] is False
        assert str(cfg2.id) in {
            r["configuration_id"] for r in r_b2.json()["recommendations"]
        }

        # Invalid & missing conversation IDs
        r_invalid = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Intel laptop", "conversation_id": "not-a-uuid"},
        )
        assert r_invalid.status_code == 422

        r_missing = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Intel laptop", "conversation_id": str(uuid.uuid4())},
        )
        assert r_missing.status_code == 404


@pytest.mark.asyncio
async def test_unverified_product_cannot_be_reused_via_conversation_history(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    _, cfg2, prov2 = await _seed_two_laptops(db_session, embedder)

    app = create_app()
    app.state.embedding_provider = embedder
    app.state.chat_model = None

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r1 = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Intel laptop with 16GB RAM under LKR 280,000"},
        )
        assert r1.status_code == 200
        conv_id = r1.json()["conversation_id"]
        assert r1.json()["recommendations"][0]["configuration_id"] == str(cfg2.id)

        # Simulate cfg2 becoming deprecated/unverified after Turn 1
        prov2.verification_status = "deprecated"
        await db_session.flush()

        # Follow-up referencing "the first one" must re-check provenance and exclude cfg2
        r2 = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Tell me more about the first one", "conversation_id": conv_id},
        )
        assert r2.status_code == 200
        assert r2.json()["recommendations"] == []

        # Persistence failure returns 503
        class _BrokenSession:
            async def execute(self, *args: Any, **kwargs: Any) -> Any:
                raise OperationalError("SELECT 1", {}, Exception("db down"))

            def add(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def flush(self) -> None:
                pass

            async def rollback(self) -> None:
                pass

            async def commit(self) -> None:
                pass

        async def override_broken() -> AsyncIterator[Any]:
            yield _BrokenSession()

        app.dependency_overrides[get_db] = override_broken
        r_503 = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Intel laptop"},
        )
        assert r_503.status_code == 503
