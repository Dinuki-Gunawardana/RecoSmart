"""PostgreSQL + LangGraph integration tests for agentic discovery and FastAPI endpoint."""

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
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import run_recommendation_agent
from app.agent.tools import build_agent_tools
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
    """Deterministic 384-dim embedder for offline integration tests."""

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


class _ScriptedToolCallingModel(BaseChatModel):
    """Deterministic mock BaseChatModel exercising LangGraph ToolNode tool calling."""

    model_name: str = "mock-tool-caller"
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "mock_tool_caller"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _ScriptedToolCallingModel:
        return _ScriptedToolCallingModel(model_name=self.model_name, bound_tools=tools)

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
                        "args": {"min_ram_gb": 16, "max_budget_lkr": 350000.0},
                        "id": "call_1",
                        "type": "tool_call",
                    }
                ],
            )
        elif len(tool_msgs) == 1:
            ai = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "retrieve_product_knowledge",
                        "args": {"query": "gaming laptop rtx", "top_k": 3},
                        "id": "call_2",
                        "type": "tool_call",
                    }
                ],
            )
        else:
            ai = AIMessage(
                content=(
                    "Based on verified specifications and fresh Kapruka pricing, "
                    "the ASUS TUF Gaming F15 (16GB RAM, LKR 320,000) matches your criteria."
                )
            )
        return ChatResult(generations=[ChatGeneration(message=ai)])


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


async def _seed_agent_catalogue(
    db_session: AsyncSession,
    embedder: _KeywordEmbeddingProvider,
) -> dict[str, ProductConfiguration]:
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

    # 1. Verified 16GB gaming laptop with fresh Kapruka offer at 320,000 LKR
    asus = Manufacturer(name=f"ASUS-{uuid.uuid4().hex[:6]}")
    db_session.add(asus)
    await db_session.flush()
    asus_fam = ProductFamily(manufacturer_id=asus.id, family_name="TUF Gaming")
    db_session.add(asus_fam)
    await db_session.flush()
    asus_cfg = ProductConfiguration(
        manufacturer_id=asus.id,
        family_id=asus_fam.id,
        canonical_name="ASUS TUF Gaming F15",
        manufacturer_sku=f"FX507-{uuid.uuid4().hex[:6]}",
        identifier_type="sku",
    )
    db_session.add(asus_cfg)
    await db_session.flush()
    db_session.add(
        ProductSpecification(
            configuration_id=asus_cfg.id,
            cpu_brand="Intel",
            cpu_model="Core i7-13620H",
            gpu_type="dedicated",
            gpu_model="RTX 4050",
            ram_gb=16,
            storage_gb=512,
            display_size_in=15.6,
            display_resolution="1920x1080",
            weight_kg=2.2,
        )
    )
    asus_src = ManufacturerSourceDocument(
        manufacturer_id=asus.id,
        document_title="ASUS TUF F15 Official Specs",
        source_type="official_techspec_page",
        document_scope="exact_sku",
        source_url="https://www.asus.com/laptops/for-gaming/tuf-gaming/asus-tuf-gaming-f15/",
        retrieved_at=now,
    )
    db_session.add(asus_src)
    await db_session.flush()
    db_session.add(
        SpecificationProvenance(
            configuration_id=asus_cfg.id,
            manufacturer_id=asus.id,
            source_document_id=asus_src.id,
            verification_status="verified",
            verified_fields_json=[
                "cpu_brand",
                "cpu_model",
                "gpu_type",
                "gpu_model",
                "ram_gb",
                "storage_gb",
                "display_size_in",
                "display_resolution",
                "weight_kg",
            ],
            conflicting_fields_json=[],
            verified_by="test_suite",
            verified_at=now,
        )
    )
    asus_lst = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-{uuid.uuid4().hex[:8]}",
        configuration_id=asus_cfg.id,
        match_status="matched_verified",
        listing_title="ASUS TUF Gaming F15 i7 16GB",
        product_url="https://www.kapruka.com/buyonline/asus-tuf-f15",
        last_seen_at=now,
    )
    db_session.add(asus_lst)
    await db_session.flush()
    db_session.add(
        PriceObservation(
            listing_id=asus_lst.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("320000.00"),
            currency="LKR",
            availability_status="in_stock",
            observed_at=now,
        )
    )

    # 2. Partial 8GB business laptop (storage_gb populated but NOT verified)
    lenovo = Manufacturer(name=f"Lenovo-{uuid.uuid4().hex[:6]}")
    db_session.add(lenovo)
    await db_session.flush()
    lenovo_fam = ProductFamily(manufacturer_id=lenovo.id, family_name="IdeaPad Slim 3")
    db_session.add(lenovo_fam)
    await db_session.flush()
    lenovo_cfg = ProductConfiguration(
        manufacturer_id=lenovo.id,
        family_id=lenovo_fam.id,
        canonical_name="Lenovo IdeaPad Slim 3",
        manufacturer_sku=f"82X7-{uuid.uuid4().hex[:6]}",
        identifier_type="mtm",
    )
    db_session.add(lenovo_cfg)
    await db_session.flush()
    db_session.add(
        ProductSpecification(
            configuration_id=lenovo_cfg.id,
            cpu_brand="Intel",
            cpu_model="Core i5-1334U",
            ram_gb=8,
            storage_gb=512,  # intentionally NOT in verified_fields_json
            display_size_in=15.6,
            display_resolution="1920x1080",
        )
    )
    lenovo_src = ManufacturerSourceDocument(
        manufacturer_id=lenovo.id,
        document_title="Lenovo IdeaPad Slim 3 PSREF",
        source_type="official_psref",
        document_scope="family_platform",
        source_url="https://psref.lenovo.com/Product/IdeaPad/IdeaPad_Slim_3_15IRU8",
        retrieved_at=now,
    )
    db_session.add(lenovo_src)
    await db_session.flush()
    db_session.add(
        SpecificationProvenance(
            configuration_id=lenovo_cfg.id,
            manufacturer_id=lenovo.id,
            source_document_id=lenovo_src.id,
            verification_status="partial",
            verified_fields_json=["cpu_brand", "ram_gb"],
            conflicting_fields_json=[],
            verified_by="test_suite",
            verified_at=now,
        )
    )
    lenovo_lst = RetailerListing(
        retailer_name="kapruka",
        external_product_id=f"KAP-{uuid.uuid4().hex[:8]}",
        configuration_id=lenovo_cfg.id,
        match_status="matched_verified",
        listing_title="Lenovo IdeaPad Slim 3 i5 8GB",
        product_url="https://www.kapruka.com/buyonline/lenovo-slim-3",
        last_seen_at=now,
    )
    db_session.add(lenovo_lst)
    await db_session.flush()
    db_session.add(
        PriceObservation(
            listing_id=lenovo_lst.id,
            sync_log_id=sync_log.id,
            price_amount=Decimal("210000.00"),
            currency="LKR",
            availability_status="in_stock",
            observed_at=now,
        )
    )
    await db_session.flush()

    await ingest_knowledge_document(
        db_session,
        configuration_id=asus_cfg.id,
        doc_type="use_case_notes",
        content="Dedicated RTX 4050 gaming laptop with 16GB RAM.",
        embedding_provider=embedder,
        source_document_id=asus_src.id,
    )
    await ingest_knowledge_document(
        db_session,
        configuration_id=lenovo_cfg.id,
        doc_type="use_case_notes",
        content="Intel business office laptop with 8GB RAM.",
        embedding_provider=embedder,
        source_document_id=lenovo_src.id,
    )

    return {"asus": asus_cfg, "lenovo": lenovo_cfg}


@pytest.mark.asyncio
async def test_langgraph_fallback_enforces_hard_constraints_and_provenance(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_agent_catalogue(db_session, embedder)

    # Hard 16GB RAM constraint must exclude the 8GB Lenovo even though both have RAG docs
    res_16gb = await run_recommendation_agent(
        db_session,
        query="Gaming laptop with 16GB RAM under 350,000 LKR",
        embedding_provider=embedder,
        chat_model=None,
    )
    assert res_16gb.response_mode == "deterministic_fallback"
    assert res_16gb.model_name is None
    assert res_16gb.needs_clarification is False
    ids = {r["configuration_id"] for r in res_16gb.recommendations}
    assert str(seeded["asus"].id) in ids
    assert str(seeded["lenovo"].id) not in ids
    assert "search_verified_laptops" in res_16gb.tool_calls_made
    assert "retrieve_product_knowledge" in res_16gb.tool_calls_made

    # Multi-match comparison masks unverified storage_gb on partial Lenovo
    res_cmp = await run_recommendation_agent(
        db_session,
        query="Compare Intel laptops under 350,000 LKR in stock",
        embedding_provider=embedder,
        chat_model=None,
    )
    assert res_cmp.comparison is not None
    assert "compare_laptops" in res_cmp.tool_calls_made
    lenovo_rec = next(
        r
        for r in res_cmp.recommendations
        if r["configuration_id"] == str(seeded["lenovo"].id)
    )
    assert lenovo_rec["verification_status"] == "partial"
    assert "storage_gb" not in lenovo_rec["verified_specs"]


@pytest.mark.asyncio
async def test_langgraph_model_driven_tool_calling_with_mock_llm(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_agent_catalogue(db_session, embedder)
    mock_llm = _ScriptedToolCallingModel()

    res = await run_recommendation_agent(
        db_session,
        query="Recommend a gaming laptop with 16GB RAM under 350,000 LKR",
        embedding_provider=embedder,
        chat_model=mock_llm,
    )
    assert res.response_mode == "llm_tool_calling"
    assert res.model_name == "mock-tool-caller"
    assert res.tool_calls_made == [
        "search_verified_laptops",
        "retrieve_product_knowledge",
    ]
    assert any(r["configuration_id"] == str(seeded["asus"].id) for r in res.recommendations)
    assert len(res.rag_citations) >= 1
    assert "ASUS TUF Gaming F15" in res.answer


@pytest.mark.asyncio
async def test_assistant_recommend_fastapi_endpoint(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    await _seed_agent_catalogue(db_session, embedder)

    app = create_app()
    app.state.embedding_provider = embedder
    app.state.chat_model = _ScriptedToolCallingModel()

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. LLM tool-calling mode
        resp = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Need a 16GB gaming laptop under 350,000 LKR"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["response_mode"] == "llm_tool_calling"
        assert body["tool_calls_made"] == [
            "search_verified_laptops",
            "retrieve_product_knowledge",
        ]

        # 2. Deterministic fallback mode (chat_model=None)
        app.state.chat_model = None
        resp_fb = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Recommend a laptop"},
        )
        assert resp_fb.status_code == 200
        fb_body = resp_fb.json()
        assert fb_body["response_mode"] == "deterministic_fallback"
        assert fb_body["needs_clarification"] is True
        assert len(fb_body["clarification_questions"]) >= 2

        # 3. Validation failure on empty query
        resp_bad = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": ""},
        )
        assert resp_bad.status_code == 422

        # 4. Controlled HTTP 503 on database operational failure
        class _BrokenSession:
            async def execute(self, *args: Any, **kwargs: Any) -> Any:
                raise OperationalError("SELECT 1", {}, Exception("connection refused"))

            def add(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def flush(self) -> None:
                pass

            async def rollback(self) -> None:
                pass

            async def commit(self) -> None:
                pass

        async def override_broken_db() -> AsyncIterator[Any]:
            yield _BrokenSession()

        app.dependency_overrides[get_db] = override_broken_db
        resp_503 = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Gaming laptop with 16GB RAM"},
        )
        assert resp_503.status_code == 503
        assert resp_503.json() == {"detail": "Database service is temporarily unavailable."}


@pytest.mark.asyncio
async def test_rag_tool_enforces_eligible_candidate_scoping(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_agent_catalogue(db_session, embedder)
    tools = {t.name: t for t in build_agent_tools(db_session, embedder)}

    # Cannot call retrieve_product_knowledge before search_verified_laptops
    pre_res = await tools["retrieve_product_knowledge"].ainvoke(
        {"query": "laptop", "top_k": 5}
    )
    assert "must be executed before" in pre_res

    # Filter strictly to 16GB RAM (only ASUS passes; 8GB Lenovo is excluded)
    await tools["search_verified_laptops"].ainvoke({"min_ram_gb": 16})

    # Attempting to request Lenovo's excluded ID must be rejected
    out_of_scope_res = await tools["retrieve_product_knowledge"].ainvoke(
        {
            "query": "business office laptop",
            "configuration_ids": [str(seeded["lenovo"].id)],
            "top_k": 5,
        }
    )
    assert "outside the eligible filtered candidate set" in out_of_scope_res

    # Omitting configuration_ids must stay scoped strictly to eligible ASUS only
    scoped_res = await tools["retrieve_product_knowledge"].ainvoke(
        {"query": "laptop", "top_k": 5}
    )
    assert str(seeded["asus"].id) in scoped_res
    assert str(seeded["lenovo"].id) not in scoped_res


@pytest.mark.asyncio
async def test_rag_tool_retrieves_all_doc_types_with_provenance_and_isolation(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    seeded = await _seed_agent_catalogue(db_session, embedder)
    asus_src = (
        await db_session.execute(
            select(ManufacturerSourceDocument).where(
                ManufacturerSourceDocument.manufacturer_id == seeded["asus"].manufacturer_id
            )
        )
    ).scalar_one()
    lenovo_src = (
        await db_session.execute(
            select(ManufacturerSourceDocument).where(
                ManufacturerSourceDocument.manufacturer_id == seeded["lenovo"].manufacturer_id
            )
        )
    ).scalar_one()
    await ingest_knowledge_document(
        db_session,
        configuration_id=seeded["asus"].id,
        doc_type="spec_summary",
        content="ASUS TUF Gaming F15: Intel Core i7-13620H, RTX 4060, 16GB RAM, 512GB SSD.",
        embedding_provider=embedder,
        source_document_id=asus_src.id,
        metadata={"source_urls": [asus_src.source_url]},
    )
    await ingest_knowledge_document(
        db_session,
        configuration_id=seeded["asus"].id,
        doc_type="use_case_notes",
        content="Use-Case Notes: ASUS TUF Gaming F15 is suited for 1080p gaming and GPU workloads.",
        embedding_provider=embedder,
        source_document_id=asus_src.id,
        metadata={"source_urls": [asus_src.source_url]},
    )
    await ingest_knowledge_document(
        db_session,
        configuration_id=seeded["asus"].id,
        doc_type="tradeoff_notes",
        content="Trade-Off Notes: ASUS TUF Gaming F15 gaming chassis prioritizes GPU performance over light travel.",
        embedding_provider=embedder,
        source_document_id=asus_src.id,
        metadata={"source_urls": [asus_src.source_url]},
    )
    await ingest_knowledge_document(
        db_session,
        configuration_id=seeded["lenovo"].id,
        doc_type="use_case_notes",
        content="Use-Case Notes: Lenovo ThinkPad E14 Gen 5 is suited for office and business productivity.",
        embedding_provider=embedder,
        source_document_id=lenovo_src.id,
        metadata={"source_urls": [lenovo_src.source_url]},
    )

    tools = {t.name: t for t in build_agent_tools(db_session, embedder)}
    await tools["search_verified_laptops"].ainvoke({})

    asus_all_raw = await tools["retrieve_product_knowledge"].ainvoke(
        {
            "query": "gaming performance and tradeoffs",
            "configuration_ids": [str(seeded["asus"].id)],
            "top_k": 5,
        }
    )
    asus_all = json.loads(asus_all_raw)
    assert {item["metadata"]["doc_type"] for item in asus_all} == {
        "spec_summary",
        "use_case_notes",
        "tradeoff_notes",
    }
    for item in asus_all:
        assert item["metadata"]["configuration_id"] == str(seeded["asus"].id)
        assert item["metadata"]["canonical_name"] == "ASUS TUF Gaming F15"
        assert item["metadata"]["source_title"] == asus_src.document_title
        assert item["metadata"]["source_url"] == asus_src.source_url

    tradeoff_only_raw = await tools["retrieve_product_knowledge"].ainvoke(
        {
            "query": "gaming tradeoffs",
            "configuration_ids": [str(seeded["asus"].id)],
            "doc_types": ["tradeoff_notes"],
            "top_k": 5,
        }
    )
    tradeoff_only = json.loads(tradeoff_only_raw)
    assert len(tradeoff_only) == 1
    assert tradeoff_only[0]["metadata"]["doc_type"] == "tradeoff_notes"

    bad_type_raw = await tools["retrieve_product_knowledge"].ainvoke(
        {"query": "laptop", "doc_types": ["invalid_type"], "top_k": 5}
    )
    assert "Unsupported doc_types" in bad_type_raw
