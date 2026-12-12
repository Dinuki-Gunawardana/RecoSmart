"""PostgreSQL + LangGraph integration tests for multi-provider failover and dedup."""

from __future__ import annotations

import math
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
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
from app.services import products as products_service


class _KeywordEmbeddingProvider:
    def _encode(self, text: str) -> list[float]:
        lowered = text.lower()
        vec = [0.0] * EMBEDDING_DIMENSION
        if "gaming" in lowered or "rtx" in lowered:
            vec[0] += 1.0
        if "intel" in lowered or "business" in lowered:
            vec[1] += 1.0
        if sum(vec) == 0.0:
            vec[2] = 1.0
        norm = math.sqrt(sum(x * x for x in vec))
        return [x / norm for x in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._encode(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._encode(text)


class _FailingChatModel(BaseChatModel):
    """Mock BaseChatModel raising a specified transient or mid-loop error."""

    model_name: str = "failing-mock"
    error_kind: str = "429"
    fail_after_first_tool: bool = False
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "failing_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _FailingChatModel:
        return _FailingChatModel(
            model_name=self.model_name,
            error_kind=self.error_kind,
            fail_after_first_tool=self.fail_after_first_tool,
            bound_tools=tools,
        )

    def _raise(self) -> None:
        req = httpx.Request("POST", "https://api.example.com/chat")
        if self.error_kind == "429":
            resp = httpx.Response(429, headers={"Retry-After": "15"}, request=req)
            raise httpx.HTTPStatusError("429 Too Many Requests", request=req, response=resp)
        if self.error_kind == "503":
            resp = httpx.Response(503, request=req)
            raise httpx.HTTPStatusError("503 Service Unavailable", request=req, response=resp)
        raise TimeoutError("Provider timed out")

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if self.fail_after_first_tool and not tool_msgs:
            ai = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_verified_laptops",
                        "args": {"min_ram_gb": 16, "max_budget_lkr": 320000.0},
                        "id": "call_primary_1",
                        "type": "tool_call",
                    }
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=ai)])
        self._raise()
        raise AssertionError("unreachable")


class _SuccessToolCallingModel(BaseChatModel):
    """Mock BaseChatModel executing search_verified_laptops and returning grounded answer."""

    model_name: str = "success-mock"
    bound_tools: Sequence[BaseTool] = ()

    @property
    def _llm_type(self) -> str:
        return "success_mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _SuccessToolCallingModel:
        return _SuccessToolCallingModel(model_name=self.model_name, bound_tools=tools)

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
                        "args": {"min_ram_gb": 16, "max_budget_lkr": 320000.0},
                        "id": "call_sec_1",
                        "type": "tool_call",
                    }
                ],
            )
        else:
            ai = AIMessage(
                content="Lenovo ThinkPad E14 Gen 5 has 16GB RAM at LKR 295,000 and is in stock."
            )
        return ChatResult(generations=[ChatGeneration(message=ai)])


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


async def _seed_laptop(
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
        document_title="ThinkPad E14 PSREF",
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
        listing_title="Lenovo ThinkPad E14 Gen 5",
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
@pytest.mark.parametrize("error_kind", ["429", "503", "timeout"])
async def test_provider_failover_and_no_duplicate_tool_execution(
    db_session: AsyncSession,
    error_kind: str,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    cfg = await _seed_laptop(db_session, embedder)

    app = create_app()
    app.state.embedding_provider = embedder
    app.state.llm_providers = [
        ConfiguredLLMProvider(
            provider="gemini",
            model_name="gemini-2.5-flash-lite",
            chat_model=_FailingChatModel(
                error_kind=error_kind,
                fail_after_first_tool=(error_kind == "429"),
            ),
        ),
        ConfiguredLLMProvider(
            provider="groq",
            model_name="openai/gpt-oss-20b",
            chat_model=_SuccessToolCallingModel(),
        ),
    ]

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    with patch(
        "app.agent.tools.svc_search_verified_laptops",
        wraps=products_service.search_verified_laptops,
    ) as spy_search:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.post(
                "/api/v1/assistant/recommend",
                json={"query": "Intel laptop with 16GB RAM under LKR 320,000"},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["response_mode"] == "llm_tool_calling"
        assert body["provider_used"] == "groq"
        assert body["failover_triggered"] is True
        assert body["conversation_id"] is not None
        assert any(r["configuration_id"] == str(cfg.id) for r in body["recommendations"])
        # Even when primary failed after calling search_verified_laptops on 429,
        # tool_cache prevented duplicate DB search execution on secondary!
        assert spy_search.call_count == 1


@pytest.mark.asyncio
async def test_both_providers_unavailable_uses_deterministic_fallback(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    cfg = await _seed_laptop(db_session, embedder)

    app = create_app()
    app.state.embedding_provider = embedder
    app.state.llm_providers = [
        ConfiguredLLMProvider(
            provider="gemini",
            model_name="gemini-2.5-flash-lite",
            chat_model=_FailingChatModel(error_kind="429"),
        ),
        ConfiguredLLMProvider(
            provider="groq",
            model_name="openai/gpt-oss-20b",
            chat_model=_FailingChatModel(error_kind="503"),
        ),
    ]

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/assistant/recommend",
            json={"query": "Intel laptop with 16GB RAM under LKR 320,000"},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["response_mode"] == "deterministic_fallback"
    assert body["provider_used"] == "deterministic_fallback"
    assert body["failover_triggered"] is True
    assert any(r["configuration_id"] == str(cfg.id) for r in body["recommendations"])


@pytest.mark.asyncio
async def test_get_laptop_details_not_duplicated_across_failover(
    db_session: AsyncSession,
) -> None:
    embedder = _KeywordEmbeddingProvider()
    cfg = await _seed_laptop(db_session, embedder)
    cfg_id_str = str(cfg.id)

    class _DetailsThen429Model(BaseChatModel):
        bound_tools: Sequence[BaseTool] = ()

        @property
        def _llm_type(self) -> str:
            return "details_then_429"

        def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _DetailsThen429Model:
            return _DetailsThen429Model(bound_tools=tools)

        def _generate(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            if not any(isinstance(m, ToolMessage) for m in messages):
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "get_laptop_details",
                                        "args": {"configuration_id": cfg_id_str},
                                        "id": "call_det_1",
                                        "type": "tool_call",
                                    }
                                ],
                            )
                        )
                    ]
                )
            req = httpx.Request("POST", "https://api.example.com/chat")
            resp = httpx.Response(429, headers={"Retry-After": "10"}, request=req)
            raise httpx.HTTPStatusError("429 Too Many Requests", request=req, response=resp)

    class _DetailsSuccessModel(BaseChatModel):
        bound_tools: Sequence[BaseTool] = ()

        @property
        def _llm_type(self) -> str:
            return "details_success"

        def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _DetailsSuccessModel:
            return _DetailsSuccessModel(bound_tools=tools)

        def _generate(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            if not any(isinstance(m, ToolMessage) for m in messages):
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "get_laptop_details",
                                        "args": {"configuration_id": cfg_id_str},
                                        "id": "call_det_2",
                                        "type": "tool_call",
                                    }
                                ],
                            )
                        )
                    ]
                )
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="Lenovo ThinkPad E14 Gen 5 has 16GB RAM at LKR 295,000 and is in stock."
                        )
                    )
                ]
            )

    app = create_app()
    app.state.embedding_provider = embedder
    app.state.llm_providers = [
        ConfiguredLLMProvider(
            provider="gemini",
            model_name="gemini-2.5-flash-lite",
            chat_model=_DetailsThen429Model(),
        ),
        ConfiguredLLMProvider(
            provider="groq",
            model_name="openai/gpt-oss-20b",
            chat_model=_DetailsSuccessModel(),
        ),
    ]

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    with patch(
        "app.agent.tools.svc_get_laptop_details",
        wraps=products_service.get_laptop_details,
    ) as spy_details:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.post(
                "/api/v1/assistant/recommend",
                json={"query": "Intel laptop with 16GB RAM under LKR 320,000"},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["provider_used"] == "groq"
        assert body["failover_triggered"] is True
        assert spy_details.call_count == 1
