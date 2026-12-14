"""End-to-end offline integration tests for Stage 6 conversational assistant."""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx
import pytest
import pytest_asyncio
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm import ConfiguredLLMProvider
from app.core.config import DEFAULT_ENV_FILE, Settings
from app.db.session import create_engine_from_settings, get_db
from app.main import create_app
from app.models.catalog import (
    Manufacturer,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
)
from app.models.provenance import ManufacturerSourceDocument, SpecificationProvenance
from app.models.retailer import PriceObservation, RetailerListing, SyncLog
from app.rag.embeddings import EMBEDDING_DIMENSION
from app.rag.ingestion import ingest_knowledge_document


class _KeywordEmbeddingProvider:
    def _encode(self, text: str) -> list[float]:
        lowered = text.lower()
        vec = [0.0] * EMBEDDING_DIMENSION
        if "programming" in lowered or "thinkpad" in lowered or "intel" in lowered:
            vec[0] += 1.0
        if "budget" in lowered or "vivobook" in lowered or "asus" in lowered:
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


async def _seed_e2e_catalogue(
    db_session: AsyncSession,
    embedder: _KeywordEmbeddingProvider,
) -> dict[str, ProductConfiguration]:
    """Seed verified (Lenovo 16GB, ASUS 8GB) and unverified (HP 32GB) configs."""
    now = datetime.now(timezone.utc)
    sync_log = SyncLog(
        source="kapruka_mcp",
        trigger_type="manual",
        started_at=now,
        finished_at=now,
        status="success",
        requests_made=1,
        listings_checked=3,
        observations_recorded=3,
    )
    db_session.add(sync_log)

    m_lenovo = Manufacturer(name=f"Lenovo-{uuid.uuid4().hex[:6]}")
    m_asus = Manufacturer(name=f"ASUS-{uuid.uuid4().hex[:6]}")
    m_hp = Manufacturer(name=f"HP-{uuid.uuid4().hex[:6]}")
    db_session.add_all([m_lenovo, m_asus, m_hp])
    await db_session.flush()

    f_lenovo = ProductFamily(manufacturer_id=m_lenovo.id, family_name="ThinkPad E14 Gen 5")
    f_asus = ProductFamily(manufacturer_id=m_asus.id, family_name="VivoBook 15")
    f_hp = ProductFamily(manufacturer_id=m_hp.id, family_name="ProBook 450")
    db_session.add_all([f_lenovo, f_asus, f_hp])
    await db_session.flush()

    c_lenovo = ProductConfiguration(
        manufacturer_id=m_lenovo.id,
        family_id=f_lenovo.id,
        canonical_name="Lenovo ThinkPad E14 Gen 5 i5 16GB",
        manufacturer_sku=f"21JK-{uuid.uuid4().hex[:6]}",
        identifier_type="mtm",
        region_code="LK",
    )
    c_asus = ProductConfiguration(
        manufacturer_id=m_asus.id,
        family_id=f_asus.id,
        canonical_name="ASUS VivoBook 15 i3 8GB",
        manufacturer_sku=f"X1504-{uuid.uuid4().hex[:6]}",
        identifier_type="part_number",
        region_code="LK",
    )
    c_hp = ProductConfiguration(
        manufacturer_id=m_hp.id,
        family_id=f_hp.id,
        canonical_name="HP ProBook 450 Unverified 32GB",
        manufacturer_sku=f"HP450-{uuid.uuid4().hex[:6]}",
        identifier_type="sku",
        region_code="LK",
    )
    db_session.add_all([c_lenovo, c_asus, c_hp])
    await db_session.flush()

    db_session.add_all([
        ProductSpecification(
            configuration_id=c_lenovo.id,
            cpu_brand="Intel",
            cpu_model="Core i5-1335U",
            ram_gb=16,
            storage_gb=512,
            display_size_in=14.0,
            display_resolution="1920x1200",
        ),
        ProductSpecification(
            configuration_id=c_asus.id,
            cpu_brand="Intel",
            cpu_model="Core i3-1315U",
            ram_gb=8,
            storage_gb=512,
            display_size_in=15.6,
            display_resolution="1920x1080",
        ),
        ProductSpecification(
            configuration_id=c_hp.id,
            cpu_brand="Intel",
            cpu_model="Core i7-1355U",
            ram_gb=32,
            storage_gb=1024,
            display_size_in=15.6,
            display_resolution="1920x1080",
        ),
    ])

    doc_lenovo = ManufacturerSourceDocument(
        manufacturer_id=m_lenovo.id,
        document_title="ThinkPad E14 Gen 5 PSREF",
        source_type="official_psref",
        document_scope="exact_sku",
        source_url=f"https://psref.lenovo.com/e14-gen5-e2e-{uuid.uuid4().hex[:6]}",
        retrieved_at=now,
    )
    doc_asus = ManufacturerSourceDocument(
        manufacturer_id=m_asus.id,
        document_title="ASUS VivoBook 15 Official Spec",
        source_type="official_techspec_page",
        document_scope="exact_sku",
        source_url=f"https://www.asus.com/vivobook-15-e2e-{uuid.uuid4().hex[:6]}",
        retrieved_at=now,
    )
    doc_hp = ManufacturerSourceDocument(
        manufacturer_id=m_hp.id,
        document_title="HP ProBook Unverified Draft",
        source_type="official_quickspecs",
        document_scope="family_platform",
        source_url=f"https://support.hp.com/probook-e2e-{uuid.uuid4().hex[:6]}",
        retrieved_at=now,
    )
    db_session.add_all([doc_lenovo, doc_asus, doc_hp])
    await db_session.flush()

    core_fields = [
        "cpu_brand",
        "cpu_model",
        "ram_gb",
        "storage_gb",
        "display_size_in",
        "display_resolution",
    ]
    db_session.add_all([
        SpecificationProvenance(
            configuration_id=c_lenovo.id,
            manufacturer_id=m_lenovo.id,
            source_document_id=doc_lenovo.id,
            verification_status="verified",
            verified_fields_json=core_fields,
            conflicting_fields_json=[],
            verified_by="e2e_seed",
            verified_at=now,
        ),
        SpecificationProvenance(
            configuration_id=c_asus.id,
            manufacturer_id=m_asus.id,
            source_document_id=doc_asus.id,
            verification_status="verified",
            verified_fields_json=core_fields,
            conflicting_fields_json=[],
            verified_by="e2e_seed",
            verified_at=now,
        ),
        SpecificationProvenance(
            configuration_id=c_hp.id,
            manufacturer_id=m_hp.id,
            source_document_id=doc_hp.id,
            verification_status="unverified",
            verified_fields_json=[],
            conflicting_fields_json=[],
            verified_by="e2e_seed",
            verified_at=now,
        ),
    ])

    l_lenovo = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-E2E-LEN-{uuid.uuid4().hex[:6]}",
        configuration_id=c_lenovo.id,
        match_status="matched_verified",
        listing_title="Lenovo ThinkPad E14 Gen 5 i5 16GB",
        product_url="https://www.kapruka.com/e2e-lenovo",
        last_seen_at=now,
    )
    l_asus = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-E2E-ASU-{uuid.uuid4().hex[:6]}",
        configuration_id=c_asus.id,
        match_status="matched_verified",
        listing_title="ASUS VivoBook 15 i3 8GB",
        product_url="https://www.kapruka.com/e2e-asus",
        last_seen_at=now,
    )
    l_hp = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-E2E-HP-{uuid.uuid4().hex[:6]}",
        configuration_id=c_hp.id,
        match_status="matched_verified",
        listing_title="HP ProBook 450 32GB",
        product_url="https://www.kapruka.com/e2e-hp",
        last_seen_at=now,
    )
    db_session.add_all([l_lenovo, l_asus, l_hp])
    await db_session.flush()

    db_session.add_all([
        PriceObservation(
            listing_id=l_lenovo.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("295000.00"),
            currency="LKR",
            availability_status="in_stock",
            observed_at=now,
        ),
        PriceObservation(
            listing_id=l_asus.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("220000.00"),
            currency="LKR",
            availability_status="unknown",
            observed_at=now,
        ),
        PriceObservation(
            listing_id=l_hp.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("240000.00"),
            currency="LKR",
            availability_status="in_stock",
            observed_at=now,
        ),
    ])
    await db_session.flush()

    await ingest_knowledge_document(
        db_session,
        configuration_id=c_lenovo.id,
        doc_type="use_case_notes",
        content=(
            "Lenovo ThinkPad E14 Gen 5 with Intel Core i5-1335U, 16GB RAM, and "
            "512GB SSD is suited for software development and programming workloads."
        ),
        embedding_provider=embedder,
        source_document_id=doc_lenovo.id,
    )
    await ingest_knowledge_document(
        db_session,
        configuration_id=c_asus.id,
        doc_type="use_case_notes",
        content="ASUS VivoBook 15 with Intel Core i3-1315U and 8GB RAM for everyday office tasks.",
        embedding_provider=embedder,
        source_document_id=doc_asus.id,
    )
    await db_session.flush()

    return {"lenovo": c_lenovo, "asus": c_asus, "hp": c_hp}


class _RagHallucinationMockModel(BaseChatModel):
    """Mock LLM that runs search + RAG tools, then attempts fabricated specs."""

    config_id: str
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "rag_hallucination_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _RagHallucinationMockModel:
        return _RagHallucinationMockModel(config_id=self.config_id, bound_tools=tools)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_msgs:
            ai = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_verified_laptops",
                        "args": {"min_ram_gb": 16, "max_price_lkr": 310000, "limit": 5},
                        "id": "call_search_1",
                        "type": "tool_call",
                    }
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=ai)])
        if len(tool_msgs) == 1:
            ai = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "retrieve_product_knowledge",
                        "args": {"query": "programming ThinkPad", "top_k": 2},
                        "id": "call_rag_1",
                        "type": "tool_call",
                    }
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=ai)])

        payload = json.dumps(
            {
                "selected_configuration_ids": [self.config_id],
                "summary": (
                    "The ThinkPad E14 Gen 5 has 64GB RAM and costs LKR 99,000, "
                    "making it great for programming."
                ),
                "trade_offs": ["Compact 14-inch form factor."],
            }
        )
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=payload))])


class _TransientErrorMockModel(BaseChatModel):
    """Mock BaseChatModel raising TimeoutError, 429, or 503."""

    error_kind: str = "timeout"
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "transient_error_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _TransientErrorMockModel:
        return _TransientErrorMockModel(error_kind=self.error_kind, bound_tools=tools)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        req = httpx.Request("POST", "https://api.example.com/v1/chat")
        if self.error_kind == "429":
            resp = httpx.Response(429, headers={"Retry-After": "10"}, request=req)
            raise httpx.HTTPStatusError("429 Too Many Requests", request=req, response=resp)
        if self.error_kind == "503":
            resp = httpx.Response(503, request=req)
            raise httpx.HTTPStatusError("503 Service Unavailable", request=req, response=resp)
        raise TimeoutError("Mock provider timeout")


class _GroundedSuccessMockModel(BaseChatModel):
    """Mock LLM that searches verified laptops and returns a clean grounded JSON answer."""

    config_id: str
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "grounded_success_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _GroundedSuccessMockModel:
        return _GroundedSuccessMockModel(config_id=self.config_id, bound_tools=tools)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_msgs:
            ai = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_verified_laptops",
                        "args": {"min_ram_gb": 16, "max_price_lkr": 310000, "limit": 5},
                        "id": "call_search_ok",
                        "type": "tool_call",
                    }
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=ai)])
        payload = json.dumps(
            {
                "selected_configuration_ids": [self.config_id],
                "summary": "Selected the verified ThinkPad E14 Gen 5 based on your requirements.",
                "trade_offs": [],
            }
        )
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=payload))])


def _build_test_app(
    db_session: AsyncSession,
    embedder: _KeywordEmbeddingProvider,
    providers: list[ConfiguredLLMProvider] | None = None,
) -> Any:
    app = create_app()
    app.state.embedding_provider = embedder
    app.state.chat_model = None
    app.state.llm_providers = providers if providers is not None else []

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    return app


@pytest.mark.asyncio
async def test_e2e_clarification_then_followup_search_and_idempotency(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_e2e_catalogue(db_session, embedder)
    app = _build_test_app(db_session, embedder, providers=[])

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Turn 1: Vague query triggers clarification and creates conversation
        r1 = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Recommend a good laptop"},
        )
        assert r1.status_code == 200
        b1 = r1.json()
        conv_id = b1["conversation_id"]
        assert b1["needs_clarification"] is True
        assert len(b1["clarification_questions"]) >= 1
        assert b1["recommendations"] == []

        # Turn 2: Clarifying constraints -> SQL hard filters exclude 8GB ASUS & unverified 32GB HP
        r2 = await client.post(
            f"/api/v1/assistant/conversations/{conv_id}/messages",
            json={"message": "For programming under LKR 310,000 with 16GB RAM"},
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["needs_clarification"] is False
        rec_ids_2 = [r["configuration_id"] for r in b2["recommendations"]]
        assert rec_ids_2[0] == str(seeded["lenovo"].id)
        assert str(seeded["hp"].id) not in rec_ids_2
        assert str(seeded["asus"].id) not in rec_ids_2

        # Turn 3: Budget adjustment retains min_ram_gb=16 and uses request_id
        r3 = await client.post(
            f"/api/v1/assistant/conversations/{conv_id}/messages",
            json={
                "message": "Increase my budget to LKR 350,000",
                "request_id": "e2e-turn-3",
            },
        )
        assert r3.status_code == 200
        b3 = r3.json()
        assert b3["constraints"]["min_ram_gb"] == 16
        assert b3["constraints"]["max_budget_lkr"] == 350000

        # Turn 4: Idempotent retry with same request_id does not duplicate turns
        r3_retry = await client.post(
            f"/api/v1/assistant/conversations/{conv_id}/messages",
            json={
                "message": "Increase my budget to LKR 350,000",
                "request_id": "e2e-turn-3",
            },
        )
        assert r3_retry.status_code == 200
        assert r3_retry.json()["answer"] == b3["answer"]

        hist_resp = await client.get(f"/api/v1/assistant/conversations/{conv_id}")
        assert hist_resp.status_code == 200
        hist = hist_resp.json()
        assert len(hist["turns"]) == 6
        assert [t["turn_index"] for t in hist["turns"]] == [0, 1, 2, 3, 4, 5]


@pytest.mark.asyncio
async def test_e2e_mocked_llm_rag_grounding_rejects_fabricated_claims(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_e2e_catalogue(db_session, embedder)
    lenovo_id = str(seeded["lenovo"].id)

    providers = [
        ConfiguredLLMProvider(
            provider="groq",
            model_name="mock-groq",
            chat_model=_RagHallucinationMockModel(config_id=lenovo_id),
        )
    ]
    app = _build_test_app(db_session, embedder, providers=providers)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Need a 16GB laptop for programming under LKR 310,000"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["response_mode"] == "llm_tool_calling"
        assert body["provider_used"] == "groq"
        assert "search_verified_laptops" in body["tool_calls_made"]
        assert "retrieve_product_knowledge" in body["tool_calls_made"]
        assert len(body["rag_citations"]) >= 1
        assert (
            "Unsupported or unverified LLM claims were replaced with verified tool facts"
            in body["answer"]
        )
        assert "16GB RAM" in body["answer"]
        assert "295,000" in body["answer"]


@pytest.mark.asyncio
async def test_e2e_timeout_failover_and_all_providers_down_preserve_persistence(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_e2e_catalogue(db_session, embedder)
    lenovo_id = str(seeded["lenovo"].id)

    failover_providers = [
        ConfiguredLLMProvider(
            provider="gemini",
            model_name="mock-gemini",
            chat_model=_TransientErrorMockModel(error_kind="timeout"),
        ),
        ConfiguredLLMProvider(
            provider="groq",
            model_name="mock-groq",
            chat_model=_GroundedSuccessMockModel(config_id=lenovo_id),
        ),
    ]
    app = _build_test_app(db_session, embedder, providers=failover_providers)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r1 = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Show me 16GB laptops under LKR 310,000"},
        )
        assert r1.status_code == 200
        b1 = r1.json()
        conv_id = b1["conversation_id"]
        assert b1["response_mode"] == "llm_tool_calling"
        assert b1["provider_used"] == "groq"
        assert b1["failover_triggered"] is True

        # Now simulate both providers unavailable (429 + 503) on the same conversation
        app.state.llm_providers = [
            ConfiguredLLMProvider(
                provider="gemini",
                model_name="mock-gemini",
                chat_model=_TransientErrorMockModel(error_kind="429"),
            ),
            ConfiguredLLMProvider(
                provider="groq",
                model_name="mock-groq",
                chat_model=_TransientErrorMockModel(error_kind="503"),
            ),
        ]
        r2 = await client.post(
            f"/api/v1/assistant/conversations/{conv_id}/messages",
            json={"message": "Increase my budget to LKR 350,000"},
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["response_mode"] == "deterministic_fallback"
        assert b2["provider_used"] == "deterministic_fallback"
        assert b2["failover_triggered"] is True
        assert b2["constraints"]["min_ram_gb"] == 16
        assert b2["constraints"]["max_budget_lkr"] == 350000

        hist = (await client.get(f"/api/v1/assistant/conversations/{conv_id}")).json()
        assert len(hist["turns"]) == 4


@pytest.mark.asyncio
async def test_e2e_api_validation_and_error_handling(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    app = _build_test_app(db_session, embedder, providers=[])

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Empty query / message -> 422
        assert (
            await client.post("/api/v1/assistant/recommend", json={"query": ""})
        ).status_code == 422

        c_resp = await client.post("/api/v1/assistant/conversations")
        assert c_resp.status_code == 201
        conv_id = c_resp.json()["id"]

        assert (
            await client.post(
                f"/api/v1/assistant/conversations/{conv_id}/messages",
                json={"message": ""},
            )
        ).status_code == 422

        # Invalid pagination and UUID -> 422
        assert (await client.get("/api/v1/assistant/conversations?limit=0")).status_code == 422
        assert (await client.get("/api/v1/assistant/conversations?limit=500")).status_code == 422
        assert (await client.get("/api/v1/assistant/conversations/not-a-uuid")).status_code == 422

        # Missing UUID -> 404 across GET, POST message, DELETE
        missing_id = str(uuid.uuid4())
        assert (await client.get(f"/api/v1/assistant/conversations/{missing_id}")).status_code == 404
        assert (
            await client.post(
                f"/api/v1/assistant/conversations/{missing_id}/messages",
                json={"message": "Show me laptops"},
            )
        ).status_code == 404
        assert (
            await client.delete(f"/api/v1/assistant/conversations/{missing_id}")
        ).status_code == 404


@pytest.mark.asyncio
async def test_e2e_interleaved_conversations_isolation_and_deletion(
    db_session: AsyncSession,
) -> None:
    """Verify two active conversations stay isolated across interleaved requests.

    Requests execute sequentially against the single savepoint-wrapped AsyncSession
    because asyncpg forbids concurrent operations on one connection.
    """
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_e2e_catalogue(db_session, embedder)
    app = _build_test_app(db_session, embedder, providers=[])

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        c1_id = (await client.post("/api/v1/assistant/conversations")).json()["id"]
        c2_id = (await client.post("/api/v1/assistant/conversations")).json()["id"]

        r1 = await client.post(
            f"/api/v1/assistant/conversations/{c1_id}/messages",
            json={"message": "Show me 16GB laptops under LKR 310,000"},
        )
        r2 = await client.post(
            f"/api/v1/assistant/conversations/{c2_id}/messages",
            json={"message": "Show me laptops under LKR 230,000"},
        )
        assert r1.status_code == 200 and r2.status_code == 200
        assert str(seeded["lenovo"].id) in [
            r["configuration_id"] for r in r1.json()["recommendations"]
        ]
        r2_ids = [r["configuration_id"] for r in r2.json()["recommendations"]]
        assert str(seeded["asus"].id) in r2_ids
        assert str(seeded["lenovo"].id) not in r2_ids

        # Delete c1 and confirm c2 remains intact
        del_resp = await client.delete(f"/api/v1/assistant/conversations/{c1_id}")
        assert del_resp.status_code == 204
        assert (await client.get(f"/api/v1/assistant/conversations/{c1_id}")).status_code == 404
        h2 = await client.get(f"/api/v1/assistant/conversations/{c2_id}")
        assert h2.status_code == 200
        assert len(h2.json()["turns"]) == 2


class _CapturingGroundedMockModel(BaseChatModel):
    """Mock LLM that records every message list passed to _generate."""

    config_id: str
    on_messages: Any = None
    call_count: int = 0
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "capturing_grounded_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _CapturingGroundedMockModel:
        return _CapturingGroundedMockModel(
            config_id=self.config_id,
            on_messages=self.on_messages,
            call_count=self.call_count,
            bound_tools=tools,
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.call_count += 1
        if self.on_messages is not None:
            self.on_messages(list(messages))
        last = messages[-1]
        if not isinstance(last, ToolMessage):
            ai = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_verified_laptops",
                        "args": {"min_ram_gb": 16, "max_budget_lkr": 350000, "limit": 5},
                        "id": f"call_cap_{self.call_count}",
                        "type": "tool_call",
                    }
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=ai)])
        payload = json.dumps(
            {
                "selected_configuration_ids": [self.config_id],
                "summary": "Verified ThinkPad E14 Gen 5 matches your constraints.",
                "trade_offs": [],
            }
        )
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=payload))])


class _InfiniteToolLoopMockModel(BaseChatModel):
    """Mock LLM that always requests a tool call to trigger GraphRecursionError."""

    calls: int = 0
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "infinite_tool_loop_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _InfiniteToolLoopMockModel:
        return _InfiniteToolLoopMockModel(calls=self.calls, bound_tools=tools)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls += 1
        ai = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_verified_laptops",
                    "args": {"min_ram_gb": 16, "max_budget_lkr": 310000 + self.calls, "limit": 5},
                    "id": f"call_loop_{self.calls}",
                    "type": "tool_call",
                }
            ],
        )
        return ChatResult(generations=[ChatGeneration(message=ai)])


class _ShouldNotBeCalledMockModel(BaseChatModel):
    """Mock LLM that records calls and fails if invoked."""

    calls: int = 0
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "should_not_be_called_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _ShouldNotBeCalledMockModel:
        return _ShouldNotBeCalledMockModel(calls=self.calls, bound_tools=tools)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls += 1
        raise AssertionError("LLM should not have been invoked.")


@pytest.mark.asyncio
async def test_regression_multiturn_system_message_first_and_not_duplicated(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_e2e_catalogue(db_session, embedder)
    captured: list[list[BaseMessage]] = []
    mock_model = _CapturingGroundedMockModel(
        config_id=str(seeded["lenovo"].id),
        on_messages=captured.append,
    )
    app = _build_test_app(
        db_session,
        embedder,
        providers=[ConfiguredLLMProvider(provider="groq", model_name="mock-groq", chat_model=mock_model)],
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r1 = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Show me 16GB laptops under LKR 310,000"},
        )
        assert r1.status_code == 200
        conv_id = r1.json()["conversation_id"]

        calls_before_turn2 = len(captured)
        r2 = await client.post(
            f"/api/v1/assistant/conversations/{conv_id}/messages",
            json={"message": "Increase my budget to LKR 350,000"},
        )
        assert r2.status_code == 200

    turn2_first_call_msgs = captured[calls_before_turn2]
    assert isinstance(turn2_first_call_msgs[0], SystemMessage)
    assert sum(1 for m in turn2_first_call_msgs if isinstance(m, SystemMessage)) == 1
    assert any(isinstance(m, HumanMessage) for m in turn2_first_call_msgs[1:])
    assert any(isinstance(m, AIMessage) for m in turn2_first_call_msgs[1:])


@pytest.mark.asyncio
async def test_regression_graph_recursion_error_falls_back_cleanly(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_e2e_catalogue(db_session, embedder)
    secondary = _ShouldNotBeCalledMockModel()
    app = _build_test_app(
        db_session,
        embedder,
        providers=[
            ConfiguredLLMProvider(
                provider="gemini",
                model_name="mock-loop",
                chat_model=_InfiniteToolLoopMockModel(),
            ),
            ConfiguredLLMProvider(
                provider="groq",
                model_name="mock-secondary",
                chat_model=secondary,
            ),
        ],
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Show me 16GB laptops under LKR 310,000"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["response_mode"] == "deterministic_fallback"
        assert body["provider_used"] == "deterministic_fallback"
        assert body["failover_triggered"] is True
        assert body["constraints"]["min_ram_gb"] == 16
        assert str(seeded["lenovo"].id) in [
            r["configuration_id"] for r in body["recommendations"]
        ]
        assert secondary.calls == 0


@pytest.mark.asyncio
async def test_regression_clarification_reports_deterministic_metadata_with_llm_configured(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    guard_model = _ShouldNotBeCalledMockModel()
    app = _build_test_app(
        db_session,
        embedder,
        providers=[
            ConfiguredLLMProvider(
                provider="groq",
                model_name="mock-groq",
                chat_model=guard_model,
            )
        ],
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Recommend a good laptop"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["needs_clarification"] is True
        assert body["response_mode"] == "deterministic_fallback"
        assert body["provider_used"] == "deterministic_fallback"
        assert body["model_name"] is None
        assert guard_model.calls == 0


class _EmptySearchThenAnswerMockModel(BaseChatModel):
    """Mock LLM that searches once, gets [], and finishes without looping."""

    call_count: int = 0
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "empty_search_then_answer_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _EmptySearchThenAnswerMockModel:
        return _EmptySearchThenAnswerMockModel(call_count=self.call_count, bound_tools=tools)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.call_count += 1
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_msgs:
            ai = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_verified_laptops",
                        "args": {"min_ram_gb": 128, "max_budget_lkr": 100000, "limit": 5},
                        "id": "call_empty_1",
                        "type": "tool_call",
                    }
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=ai)])
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="No verified laptops matched 128GB RAM under LKR 100,000."
                    )
                )
            ]
        )


@pytest.mark.asyncio
async def test_regression_empty_search_allows_llm_to_finish_without_looping(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    await _seed_e2e_catalogue(db_session, embedder)
    app = _build_test_app(
        db_session,
        embedder,
        providers=[
            ConfiguredLLMProvider(
                provider="groq",
                model_name="mock-groq",
                chat_model=_EmptySearchThenAnswerMockModel(),
            )
        ],
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Show me 128GB RAM laptops under LKR 100,000"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["response_mode"] == "llm_tool_calling"
        assert body["provider_used"] == "groq"
        assert body["failover_triggered"] is False
        assert body["recommendations"] == []
        assert body["tool_calls_made"] == ["search_verified_laptops"]


@pytest.mark.asyncio
async def test_regression_optional_retailer_pricing_and_stale_handling(
    db_session: AsyncSession,
) -> None:
    """Verified laptops without Kapruka offers or with stale offers stay eligible with honest labels."""
    now = datetime.now(timezone.utc)
    from datetime import timedelta

    from sqlalchemy import select

    mfg = (await db_session.execute(select(Manufacturer).where(Manufacturer.name == "Dell"))).scalar_one_or_none()
    if mfg is None:
        mfg = Manufacturer(name="Dell")
        db_session.add(mfg)
        await db_session.flush()
    fam = ProductFamily(manufacturer_id=mfg.id, family_name="Latitude 5440")
    db_session.add(fam)
    await db_session.flush()

    c_unpriced = ProductConfiguration(
        manufacturer_id=mfg.id,
        family_id=fam.id,
        canonical_name="Dell Latitude 5440 Unpriced 16GB",
        manufacturer_sku=f"LAT5440-{uuid.uuid4().hex[:6]}",
        identifier_type="sku",
        region_code="LK",
    )
    c_stale = ProductConfiguration(
        manufacturer_id=mfg.id,
        family_id=fam.id,
        canonical_name="Dell Latitude 5440 Stale 16GB",
        manufacturer_sku=f"LATSTALE-{uuid.uuid4().hex[:6]}",
        identifier_type="sku",
        region_code="LK",
    )
    c_over_budget = ProductConfiguration(
        manufacturer_id=mfg.id,
        family_id=fam.id,
        canonical_name="Dell Latitude 5440 OverBudget 16GB",
        manufacturer_sku=f"LATOVER-{uuid.uuid4().hex[:6]}",
        identifier_type="sku",
        region_code="LK",
    )
    db_session.add_all([c_unpriced, c_stale, c_over_budget])
    await db_session.flush()

    for cfg in (c_unpriced, c_stale, c_over_budget):
        db_session.add(
            ProductSpecification(
                configuration_id=cfg.id,
                cpu_brand="Intel",
                cpu_model="Core i5-1335U",
                ram_gb=16,
                storage_gb=512,
                display_size_in=14.0,
                display_resolution="1920x1080",
            )
        )

    doc = ManufacturerSourceDocument(
        manufacturer_id=mfg.id,
        document_title="Dell Latitude 5440 Spec Sheet",
        source_type="official_techspec_page",
        document_scope="exact_sku",
        source_url=f"https://www.dell.com/latitude-5440-{uuid.uuid4().hex[:6]}",
        retrieved_at=now,
    )
    db_session.add(doc)
    await db_session.flush()

    core_fields = [
        "cpu_brand",
        "cpu_model",
        "ram_gb",
        "storage_gb",
        "display_size_in",
        "display_resolution",
    ]
    for cfg in (c_unpriced, c_stale, c_over_budget):
        db_session.add(
            SpecificationProvenance(
                configuration_id=cfg.id,
                manufacturer_id=mfg.id,
                source_document_id=doc.id,
                verification_status="verified",
                verified_fields_json=core_fields,
                conflicting_fields_json=[],
                verified_by="task3_test",
                verified_at=now,
            )
        )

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

    l_stale = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-STALE-{uuid.uuid4().hex[:6]}",
        configuration_id=c_stale.id,
        match_status="matched_verified",
        listing_title="Dell Latitude 5440 Stale",
        product_url="https://www.kapruka.com/stale-5440",
        last_seen_at=now - timedelta(hours=72),
    )
    l_over = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-OVER-{uuid.uuid4().hex[:6]}",
        configuration_id=c_over_budget.id,
        match_status="matched_verified",
        listing_title="Dell Latitude 5440 OverBudget",
        product_url="https://www.kapruka.com/over-5440",
        last_seen_at=now,
    )
    db_session.add_all([l_stale, l_over])
    await db_session.flush()

    db_session.add_all([
        PriceObservation(
            listing_id=l_stale.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("210000.00"),
            currency="LKR",
            availability_status="unknown",
            observed_at=now - timedelta(hours=72),
        ),
        PriceObservation(
            listing_id=l_over.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("450000.00"),
            currency="LKR",
            availability_status="in_stock",
            observed_at=now,
        ),
    ])
    await db_session.flush()

    embedder = _KeywordEmbeddingProvider()
    app = _build_test_app(db_session, embedder, providers=[])
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Show me Dell 16GB laptops under LKR 250,000", "top_k": 5},
        )
        assert resp.status_code == 200
        body = resp.json()
        recs = {r["configuration_id"]: r for r in body["recommendations"]}

        # Over-budget fresh price is excluded; unpriced and stale-only verified specs remain eligible
        assert str(c_over_budget.id) not in recs
        assert str(c_unpriced.id) in recs
        assert str(c_stale.id) in recs

        # Missing/stale prices remain null (never 0) and budget fit is explicitly unconfirmed
        assert recs[str(c_unpriced.id)]["lowest_fresh_price_lkr"] is None
        assert recs[str(c_unpriced.id)]["budget_status"] == "price_unavailable"
        assert "budget fit not confirmed" in recs[str(c_unpriced.id)]["price_note"].lower()
        assert "Price unavailable" in body["answer"]

        assert recs[str(c_stale.id)]["lowest_fresh_price_lkr"] is None
        assert recs[str(c_stale.id)]["offers"][0]["is_stale"] is True
        assert recs[str(c_stale.id)]["offers"][0]["availability_status"] == "unknown"


class _AlwaysIdenticalToolCallMockModel(BaseChatModel):
    """Mock LLM that repeatedly emits the exact same tool call."""

    calls: int = 0
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "always_identical_tool_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _AlwaysIdenticalToolCallMockModel:
        return _AlwaysIdenticalToolCallMockModel(calls=self.calls, bound_tools=tools)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls += 1
        ai = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_verified_laptops",
                    "args": {"min_ram_gb": 16, "max_budget_lkr": 310000, "limit": 5},
                    "id": f"call_dup_{self.calls}",
                    "type": "tool_call",
                }
            ],
        )
        return ChatResult(generations=[ChatGeneration(message=ai)])


class _MixedAndDifferentArgsMockModel(BaseChatModel):
    """Mock LLM testing different args, different tools, and mixed duplicate batches."""

    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "mixed_and_diff_args_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _MixedAndDifferentArgsMockModel:
        return _MixedAndDifferentArgsMockModel(bound_tools=tools)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_msgs:
            # Batch of 2 calls to same tool with DIFFERENT args
            ai = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_verified_laptops",
                        "args": {"min_ram_gb": 16, "max_budget_lkr": 310000, "limit": 5},
                        "id": "call_diff_1",
                        "type": "tool_call",
                    },
                    {
                        "name": "search_verified_laptops",
                        "args": {"min_ram_gb": 8, "max_budget_lkr": 250000, "limit": 5},
                        "id": "call_diff_2",
                        "type": "tool_call",
                    },
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=ai)])
        if len(tool_msgs) == 2:
            # Mixed batch: 1 exact duplicate + 1 new tool (retrieve_product_knowledge)
            ai = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_verified_laptops",
                        "args": {"limit": 5, "max_budget_lkr": 310000, "min_ram_gb": 16},
                        "id": "call_dup_skip",
                        "type": "tool_call",
                    },
                    {
                        "name": "retrieve_product_knowledge",
                        "args": {"query": "programming ThinkPad", "top_k": 2},
                        "id": "call_rag_new",
                        "type": "tool_call",
                    },
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=ai)])
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(content="Verified 16GB and 8GB options compared.")
                )
            ]
        )


@pytest.mark.asyncio
async def test_regression_duplicate_identical_tool_call_routed_to_synthesis_and_isolated(
    db_session: AsyncSession,
) -> None:
    from unittest.mock import patch
    from app.agent import tools as agent_tools_module

    embedder = _KeywordEmbeddingProvider()
    await _seed_e2e_catalogue(db_session, embedder)
    app = _build_test_app(
        db_session,
        embedder,
        providers=[
            ConfiguredLLMProvider(
                provider="groq",
                model_name="mock-groq",
                chat_model=_AlwaysIdenticalToolCallMockModel(),
            )
        ],
    )

    transport = httpx.ASGITransport(app=app)
    with patch.object(
        agent_tools_module,
        "svc_search_verified_laptops",
        wraps=agent_tools_module.svc_search_verified_laptops,
    ) as spy_search:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r1 = await client.post(
                "/api/v1/assistant/recommend",
                json={"query": "Show me 16GB laptops under LKR 310,000"},
            )
            assert r1.status_code == 200
            b1 = r1.json()
            assert b1["response_mode"] == "llm_tool_calling"
            assert b1["failover_triggered"] is False
            assert b1["tool_calls_made"] == ["search_verified_laptops"]
            assert spy_search.call_count == 1

            # Independent run must NOT be blocked by Run 1's duplicate tracking
            r2 = await client.post(
                "/api/v1/assistant/recommend",
                json={"query": "Show me 16GB laptops under LKR 310,000"},
            )
            assert r2.status_code == 200
            b2 = r2.json()
            assert b2["response_mode"] == "llm_tool_calling"
            assert b2["tool_calls_made"] == ["search_verified_laptops"]
            assert spy_search.call_count == 2


@pytest.mark.asyncio
async def test_regression_different_args_different_tools_and_mixed_batch_allowed(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    await _seed_e2e_catalogue(db_session, embedder)
    app = _build_test_app(
        db_session,
        embedder,
        providers=[
            ConfiguredLLMProvider(
                provider="groq",
                model_name="mock-groq",
                chat_model=_MixedAndDifferentArgsMockModel(),
            )
        ],
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Show me 16GB laptops under LKR 310,000"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["response_mode"] == "llm_tool_calling"
        assert body["tool_calls_made"] == [
            "search_verified_laptops",
            "search_verified_laptops",
            "retrieve_product_knowledge",
        ]
        assert len(body["rag_citations"]) >= 1


@pytest.mark.asyncio
async def test_r4_historical_and_older_historical_never_confirm_budget_even_with_exclude_stale_false(
    db_session: AsyncSession,
) -> None:
    """Observations >24h ('historical') and >30d ('older_historical') never confirm budget fit."""
    from datetime import timedelta
    from sqlalchemy import select
    from app.services.products import search_verified_laptops

    now = datetime.now(timezone.utc)
    mfg = (await db_session.execute(select(Manufacturer).where(Manufacturer.name == "Dell"))).scalar_one_or_none()
    if mfg is None:
        mfg = Manufacturer(name="Dell")
        db_session.add(mfg)
        await db_session.flush()
    fam = ProductFamily(manufacturer_id=mfg.id, family_name="Latitude R4")
    db_session.add(fam)
    await db_session.flush()

    c_hist = ProductConfiguration(
        manufacturer_id=mfg.id,
        family_id=fam.id,
        canonical_name="Dell Latitude R4 Historical 16GB",
        manufacturer_sku=f"R4HIST-{uuid.uuid4().hex[:6]}",
        identifier_type="sku",
        region_code="LK",
    )
    c_old = ProductConfiguration(
        manufacturer_id=mfg.id,
        family_id=fam.id,
        canonical_name="Dell Latitude R4 OlderHistorical 16GB",
        manufacturer_sku=f"R4OLD-{uuid.uuid4().hex[:6]}",
        identifier_type="sku",
        region_code="LK",
    )
    db_session.add_all([c_hist, c_old])
    await db_session.flush()

    for cfg in (c_hist, c_old):
        db_session.add(
            ProductSpecification(
                configuration_id=cfg.id,
                cpu_brand="Intel",
                cpu_model="Core i5-1335U",
                ram_gb=16,
                storage_gb=512,
                display_size_in=14.0,
                display_resolution="1920x1080",
            )
        )

    doc = ManufacturerSourceDocument(
        manufacturer_id=mfg.id,
        document_title="Dell R4 Official Spec",
        source_type="official_techspec_page",
        document_scope="exact_sku",
        source_url=f"https://www.dell.com/r4-{uuid.uuid4().hex[:6]}",
        retrieved_at=now,
    )
    db_session.add(doc)
    await db_session.flush()

    core_fields = ["cpu_brand", "cpu_model", "ram_gb", "storage_gb", "display_size_in", "display_resolution"]
    for cfg in (c_hist, c_old):
        db_session.add(
            SpecificationProvenance(
                configuration_id=cfg.id,
                manufacturer_id=mfg.id,
                source_document_id=doc.id,
                verification_status="verified",
                verified_fields_json=core_fields,
                conflicting_fields_json=[],
                verified_by="r4_test",
                verified_at=now,
            )
        )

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

    l_hist = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-R4H-{uuid.uuid4().hex[:6]}",
        configuration_id=c_hist.id,
        match_status="matched_verified",
        listing_title="Dell R4 Historical",
        product_url="https://www.kapruka.com/r4-hist",
        last_seen_at=now - timedelta(days=5),
    )
    l_old = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-R4O-{uuid.uuid4().hex[:6]}",
        configuration_id=c_old.id,
        match_status="matched_verified",
        listing_title="Dell R4 OlderHistorical",
        product_url="https://www.kapruka.com/r4-old",
        last_seen_at=now - timedelta(days=45),
    )
    db_session.add_all([l_hist, l_old])
    await db_session.flush()

    db_session.add_all([
        PriceObservation(
            listing_id=l_hist.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("200000.00"),
            currency="LKR",
            availability_status="in_stock",
            observed_at=now - timedelta(days=5),
        ),
        PriceObservation(
            listing_id=l_old.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("190000.00"),
            currency="LKR",
            availability_status="in_stock",
            observed_at=now - timedelta(days=45),
        ),
    ])
    await db_session.flush()

    # Even with exclude_stale=False, historical/older_historical offers must NOT confirm budget fit
    results = await search_verified_laptops(
        db_session,
        max_budget_lkr=250000.0,
        min_ram_gb=16,
        manufacturer="Dell",
        exclude_stale=False,
        limit=10,
    )
    by_id = {r.configuration_id: r for r in results}
    assert str(c_hist.id) in by_id
    assert str(c_old.id) in by_id

    assert by_id[str(c_hist.id)].lowest_fresh_price_lkr is None
    assert by_id[str(c_hist.id)].budget_status == "price_unavailable"
    assert by_id[str(c_hist.id)].offers[0].freshness_tier == "historical"

    assert by_id[str(c_old.id)].lowest_fresh_price_lkr is None
    assert by_id[str(c_old.id)].budget_status == "price_unavailable"
    assert by_id[str(c_old.id)].offers[0].freshness_tier == "older_historical"
    assert "Older historical" in (by_id[str(c_old.id)].price_note or "")
