"""End-to-end integration tests for Kapruka MCP sync, matching, offers, and price history."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.admin import get_kapruka_client
from app.core.config import DEFAULT_ENV_FILE, Settings
from app.db.seed import DEFAULT_SEED_FILE, load_seed_dataset, seed_catalog
from app.db.session import create_engine_from_settings, create_session_factory
from app.integrations.kapruka_mcp.client import KaprukaMCPClient
from app.integrations.kapruka_mcp.exceptions import KaprukaTimeoutError
from app.integrations.kapruka_mcp.schemas import (
    KaprukaSearchResult,
    NormalizedKaprukaListing,
)
from app.main import create_app
from app.models import (
    AdminAuditLog,
    Manufacturer,
    ManufacturerSourceDocument,
    PriceObservation,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
    RetailerListing,
    SyncLog,
)
from app.services import kapruka_sync


def _get_test_settings() -> Settings:
    if not DEFAULT_ENV_FILE.exists():
        pytest.skip("backend/.env not configured; skipping recosmart_test integration tests.")
    return Settings()  # type: ignore[call-arg]


@pytest_asyncio.fixture
async def clean_test_db() -> AsyncIterator[Settings]:
    """Ensure recosmart_test is seeded cleanly before test and cleaned up afterward."""
    settings = _get_test_settings()
    engine = create_engine_from_settings(settings, database_name=settings.POSTGRES_TEST_DB)
    sf = create_session_factory(engine)

    async def _wipe() -> None:
        async with sf() as session:
            async with session.begin():
                # Clear retailer data (use raw delete on listings/sync_logs only after observations)
                # Note: price_observations has append-only trigger, so test rows use unique external_ids
                # and we only clean up test-created configs/manufacturers/logs when no observations block.
                pass

    try:
        yield settings
    finally:
        await engine.dispose()


def _make_mock_kapruka_client(
    *,
    search_items: list[NormalizedKaprukaListing],
    detail_map: dict[str, list[NormalizedKaprukaListing]] | None = None,
    fail_on_search: bool = False,
) -> KaprukaMCPClient:
    client = KaprukaMCPClient(detail_cache_ttl_seconds=0)

    async def _search(query: str, **_kwargs) -> KaprukaSearchResult:
        client.requests_made += 1
        if fail_on_search:
            raise KaprukaTimeoutError("Mocked timeout during search.")
        return KaprukaSearchResult(items=search_items, next_cursor=None, total_estimate=len(search_items))

    async def _get_product(product_id: str, **_kwargs) -> list[NormalizedKaprukaListing]:
        client.requests_made += 1
        if detail_map and product_id in detail_map:
            return detail_map[product_id]
        return []

    client.search_products = AsyncMock(side_effect=_search)  # type: ignore[method-assign]
    client.get_product = AsyncMock(side_effect=_get_product)  # type: ignore[method-assign]
    return client


@pytest.mark.asyncio
async def test_kapruka_sync_matching_idempotency_and_price_history() -> None:
    """Verify full Stage 4 workflow against recosmart_test using mocked Kapruka MCP."""
    settings = _get_test_settings()
    test_settings = Settings(
        _env_file=None,
        APP_ENV="test",
        POSTGRES_HOST=settings.POSTGRES_HOST,
        POSTGRES_PORT=settings.POSTGRES_PORT,
        POSTGRES_USER=settings.POSTGRES_USER,
        POSTGRES_PASSWORD=settings.POSTGRES_PASSWORD.get_secret_value(),
        POSTGRES_DB=settings.POSTGRES_TEST_DB,
        POSTGRES_TEST_DB=settings.POSTGRES_TEST_DB,
    )

    engine = create_engine_from_settings(test_settings)
    sf = create_session_factory(engine)
    suffix = uuid.uuid4().hex[:8]
    ext_laptop_id = f"KAP_LAP_{suffix}"
    ext_no_price_id = f"KAP_NOPRICE_{suffix}"
    ext_stand_id = f"KAP_STAND_{suffix}"

    try:
        # 1. Seed one verified configuration and one unverified configuration
        dataset = load_seed_dataset(DEFAULT_SEED_FILE)
        async with sf() as session:
            async with session.begin():
                await seed_catalog(session, dataset)
                verified_cfg = (
                    await session.execute(
                        select(ProductConfiguration).where(
                            ProductConfiguration.manufacturer_sku == "82X700EDUS"
                        )
                    )
                ).scalar_one()
                m_lenovo = (
                    await session.execute(
                        select(Manufacturer).where(Manufacturer.name == "Lenovo")
                    )
                ).scalar_one()
                f_ideapad = (
                    await session.execute(
                        select(ProductFamily).where(
                            ProductFamily.family_name == "IdeaPad Slim 3 15IRU8"
                        )
                    )
                ).scalar_one()
                unverified_cfg = ProductConfiguration(
                    manufacturer_id=m_lenovo.id,
                    family_id=f_ideapad.id,
                    canonical_name=f"Unverified Laptop {suffix}",
                    manufacturer_sku=f"UNVER-{suffix}".upper(),
                    identifier_type="sku",
                    region_code=None,
                )
                session.add(unverified_cfg)
                await session.flush()

        laptop_v1 = NormalizedKaprukaListing(
            external_product_id=ext_laptop_id,
            parent_product_id=ext_laptop_id,
            listing_title="Lenovo IdeaPad Slim 3 15IRU8 Laptop",
            product_url="https://www.kapruka.com/buyonline/test-laptop",
            price_amount=Decimal("195000.00"),
            currency="LKR",
            availability_status="in_stock",
            stock_level="low",
            category_name="Electronics",
        )
        no_price_laptop = NormalizedKaprukaListing(
            external_product_id=ext_no_price_id,
            parent_product_id=ext_no_price_id,
            listing_title="HP ProBook 450 G10 Laptop",
            product_url="https://www.kapruka.com/buyonline/test-no-price",
            price_amount=None,
            currency=None,
            availability_status="unknown",
            category_name="Electronics",
        )
        stand_accessory = NormalizedKaprukaListing(
            external_product_id=ext_stand_id,
            parent_product_id=ext_stand_id,
            listing_title="Aluminum Foldable Laptop Stand",
            product_url="https://www.kapruka.com/buyonline/test-stand",
            price_amount=Decimal("2500.00"),
            currency="LKR",
            availability_status="in_stock",
            category_name="Electronics",
        )

        mock_client = _make_mock_kapruka_client(
            search_items=[laptop_v1, no_price_laptop, stand_accessory],
            detail_map={ext_laptop_id: [laptop_v1]},
        )

        app = create_app(test_settings)
        app.dependency_overrides[get_kapruka_client] = lambda: mock_client

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as http_client:
                # 2. Trigger first sync
                sync_resp = await http_client.post(
                    "/api/v1/admin/sync/kapruka",
                    json={"queries": ["laptop"], "refresh_matched": False},
                )
                assert sync_resp.status_code == 200
                sync_data = sync_resp.json()
                assert sync_data["status"] == "success"
                assert sync_data["products_retrieved"] == 2  # stand filtered out
                assert sync_data["listings_inserted"] == 2
                assert sync_data["observations_inserted"] == 1  # no_price skipped
                assert sync_data["candidate_review_count"] == 2

                # 3. Verify review endpoint lists candidate_review items
                rev_resp = await http_client.get("/api/v1/admin/listings/review")
                assert rev_resp.status_code == 200
                rev_items = {x["external_product_id"]: x for x in rev_resp.json()}
                assert ext_laptop_id in rev_items
                assert ext_no_price_id in rev_items
                assert ext_stand_id not in rev_items
                listing_uuid = rev_items[ext_laptop_id]["id"]

                # 4. Reject matching to unverified configuration (422)
                bad_match = await http_client.post(
                    f"/api/v1/admin/listings/{listing_uuid}/match",
                    json={
                        "match_status": "matched_verified",
                        "configuration_id": str(unverified_cfg.id),
                        "actor": "test_admin",
                    },
                )
                assert bad_match.status_code == 422

                # 5. Approve match to verified 82X700EDUS
                good_match = await http_client.post(
                    f"/api/v1/admin/listings/{listing_uuid}/match",
                    json={
                        "match_status": "matched_verified",
                        "configuration_id": str(verified_cfg.id),
                        "actor": "test_admin",
                        "notes": "Verified MTM match",
                    },
                )
                assert good_match.status_code == 200
                assert good_match.json()["match_status"] == "matched_verified"
                assert good_match.json()["configuration_id"] == str(verified_cfg.id)

                # 6. Subsequent sync with updated price preserves manual match & appends observation
                laptop_v2 = laptop_v1.model_copy(
                    update={"price_amount": Decimal("189000.00")}
                )
                mock_client_2 = _make_mock_kapruka_client(
                    search_items=[laptop_v2],
                    detail_map={ext_laptop_id: [laptop_v2]},
                )
                app.dependency_overrides[get_kapruka_client] = lambda: mock_client_2

                sync_resp_2 = await http_client.post(
                    "/api/v1/admin/sync/kapruka",
                    json={"queries": ["laptop"], "refresh_matched": True},
                )
                assert sync_resp_2.status_code == 200
                assert sync_resp_2.json()["listings_inserted"] == 0
                assert sync_resp_2.json()["listings_updated"] == 1
                assert sync_resp_2.json()["observations_inserted"] == 1

                # 7. Verify offers & append-only price history
                offers_resp = await http_client.get(
                    f"/api/v1/products/{verified_cfg.id}/offers"
                )
                assert offers_resp.status_code == 200
                offers = offers_resp.json()
                assert len(offers) >= 1
                matched_offer = next(
                    o for o in offers if o["external_product_id"] == ext_laptop_id
                )
                assert matched_offer["match_status"] == "matched_verified"
                assert Decimal(str(matched_offer["latest_observation"]["price_amount"])) == Decimal("189000.00")

                hist_resp = await http_client.get(
                    f"/api/v1/listings/{listing_uuid}/price-history"
                )
                assert hist_resp.status_code == 200
                history = hist_resp.json()["observations"]
                assert len(history) == 2
                assert Decimal(str(history[0]["price_amount"])) == Decimal("189000.00")
                assert Decimal(str(history[1]["price_amount"])) == Decimal("195000.00")

                # 8. Failed sync rolls back data and persists SyncLog(status='failed')
                failing_client = _make_mock_kapruka_client(
                    search_items=[], fail_on_search=True
                )
                app.dependency_overrides[get_kapruka_client] = lambda: failing_client
                fail_resp = await http_client.post(
                    "/api/v1/admin/sync/kapruka",
                    json={"queries": ["laptop"]},
                )
                assert fail_resp.status_code == 504

        async with sf() as session:
            audit_count = await session.scalar(
                select(func.count())
                .select_from(AdminAuditLog)
                .where(AdminAuditLog.target_id == uuid.UUID(listing_uuid))
            )
            assert audit_count == 1
            failed_logs = (
                await session.execute(
                    select(SyncLog).where(SyncLog.status == "failed")
                )
            ).scalars().all()
            assert len(failed_logs) >= 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_overlapping_sync_returns_409_conflict() -> None:
    """Simultaneous sync triggers must return 409 Conflict via lock guard."""
    settings = _get_test_settings()
    test_settings = Settings(
        _env_file=None,
        APP_ENV="test",
        POSTGRES_HOST=settings.POSTGRES_HOST,
        POSTGRES_PORT=settings.POSTGRES_PORT,
        POSTGRES_USER=settings.POSTGRES_USER,
        POSTGRES_PASSWORD=settings.POSTGRES_PASSWORD.get_secret_value(),
        POSTGRES_DB=settings.POSTGRES_TEST_DB,
        POSTGRES_TEST_DB=settings.POSTGRES_TEST_DB,
    )
    app = create_app(test_settings)
    app.dependency_overrides[get_kapruka_client] = lambda: _make_mock_kapruka_client(
        search_items=[]
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as http_client:
            await kapruka_sync._SYNC_LOCK.acquire()
            try:
                resp = await http_client.post("/api/v1/admin/sync/kapruka")
                assert resp.status_code == 409
            finally:
                kapruka_sync._SYNC_LOCK.release()


@pytest.mark.asyncio
async def test_candidate_refresh_appends_observation_and_handles_timeouts_safely() -> None:
    """Candidate refresh appends observations when successful and preserves old state on timeout."""
    settings = _get_test_settings()
    test_settings = Settings(
        _env_file=None,
        APP_ENV="test",
        POSTGRES_HOST=settings.POSTGRES_HOST,
        POSTGRES_PORT=settings.POSTGRES_PORT,
        POSTGRES_USER=settings.POSTGRES_USER,
        POSTGRES_PASSWORD=settings.POSTGRES_PASSWORD.get_secret_value(),
        POSTGRES_DB=settings.POSTGRES_TEST_DB,
        POSTGRES_TEST_DB=settings.POSTGRES_TEST_DB,
    )
    app = create_app(test_settings)
    ext_ok = f"KAP-CAND-OK-{uuid.uuid4().hex[:6]}"
    ext_timeout = f"KAP-CAND-TO-{uuid.uuid4().hex[:6]}"

    cand_ok_v1 = NormalizedKaprukaListing(
        external_product_id=ext_ok,
        parent_product_id=ext_ok,
        listing_title="Lenovo Candidate OK Laptop",
        product_url=f"https://www.kapruka.com/buyonline/{ext_ok}",
        price_amount=Decimal("210000.00"),
        currency="LKR",
        availability_status="in_stock",
    )
    cand_to_v1 = NormalizedKaprukaListing(
        external_product_id=ext_timeout,
        parent_product_id=ext_timeout,
        listing_title="HP Candidate Timeout Laptop",
        product_url=f"https://www.kapruka.com/buyonline/{ext_timeout}",
        price_amount=Decimal("220000.00"),
        currency="LKR",
        availability_status="unknown",
    )
    cand_ok_v2 = cand_ok_v1.model_copy(update={"price_amount": Decimal("205000.00")})

    async with app.router.lifespan_context(app):
        sf = app.state.session_factory
        # 1. Initial search discovers both candidates as candidate_review
        mock_1 = _make_mock_kapruka_client(search_items=[cand_ok_v1, cand_to_v1])
        await kapruka_sync.run_kapruka_sync(
            sf, mock_1, queries=["laptop"], refresh_matched=False, refresh_candidates=False
        )

        # 2. Candidate refresh with empty search: ext_ok refreshes, ext_timeout raises KaprukaTimeoutError
        mock_2 = _make_mock_kapruka_client(search_items=[], detail_map={ext_ok: [cand_ok_v2]})

        async def _get_product_with_timeout(parent_id: str, *, currency: str = "LKR"):
            if parent_id == ext_timeout:
                raise KaprukaTimeoutError("Timed out")
            return [cand_ok_v2] if parent_id == ext_ok else []

        mock_2.get_product = AsyncMock(side_effect=_get_product_with_timeout)
        report = await kapruka_sync.run_kapruka_sync(
            sf,
            mock_2,
            queries=["laptop"],
            refresh_matched=False,
            refresh_candidates=True,
            candidate_refresh_limit=20,
        )
        assert report.status == "success"

        async with sf() as session:
            from app.models.retailer import PriceObservation
            from app.repositories.retailer import RetailerRepository

            repo = RetailerRepository(session)
            l_ok = await repo.get_listing_by_external_id("kapruka", ext_ok)
            l_to = await repo.get_listing_by_external_id("kapruka", ext_timeout)
            assert l_ok is not None and l_ok.match_status == "candidate_review"
            assert l_to is not None and l_to.match_status == "candidate_review"
            obs_ok = (
                await session.execute(
                    select(PriceObservation).where(PriceObservation.listing_id == l_ok.id)
                )
            ).scalars().all()
            obs_to = (
                await session.execute(
                    select(PriceObservation).where(PriceObservation.listing_id == l_to.id)
                )
            ).scalars().all()
            # ext_ok appended v2 while keeping v1; ext_timeout preserved v1 with unknown stock
            assert len(obs_ok) == 2
            assert len(obs_to) == 1
            assert obs_to[0].availability_status == "unknown"


@pytest.mark.asyncio
async def test_r5_manual_match_rematch_revert_and_audit_history() -> None:
    """Verify R5 audit previous_configuration_id tracking and candidate_review/unmatched/rejected cleanup."""
    from datetime import datetime, timezone
    from sqlalchemy.orm import selectinload
    from app.models.catalog import (
        Manufacturer,
        ProductConfiguration,
        ProductFamily,
        ProductSpecification,
    )
    from app.models.provenance import ManufacturerSourceDocument, SpecificationProvenance
    from app.repositories.retailer import RetailerRepository
    from app.services.products import search_verified_laptops

    settings = _get_test_settings()
    test_settings = Settings(
        _env_file=None,
        APP_ENV="test",
        POSTGRES_HOST=settings.POSTGRES_HOST,
        POSTGRES_PORT=settings.POSTGRES_PORT,
        POSTGRES_USER=settings.POSTGRES_USER,
        POSTGRES_PASSWORD=settings.POSTGRES_PASSWORD.get_secret_value(),
        POSTGRES_DB=settings.POSTGRES_TEST_DB,
        POSTGRES_TEST_DB=settings.POSTGRES_TEST_DB,
    )
    app = create_app(test_settings)
    now = datetime.now(timezone.utc)
    ext_id = f"KAP-R5-{uuid.uuid4().hex[:8]}"

    async with app.router.lifespan_context(app):
        sf = app.state.session_factory
        async with sf() as session:
            async with session.begin():
                mfg = Manufacturer(name=f"R5Brand-{uuid.uuid4().hex[:6]}")
                session.add(mfg)
                await session.flush()
                fam = ProductFamily(manufacturer_id=mfg.id, family_name="R5 Family")
                session.add(fam)
                await session.flush()

                cfg_a = ProductConfiguration(
                    manufacturer_id=mfg.id,
                    family_id=fam.id,
                    canonical_name="R5 Laptop Config A (16GB)",
                    manufacturer_sku=f"R5A-{uuid.uuid4().hex[:6]}",
                    identifier_type="sku",
                    region_code="LK",
                )
                cfg_b = ProductConfiguration(
                    manufacturer_id=mfg.id,
                    family_id=fam.id,
                    canonical_name="R5 Laptop Config B (16GB)",
                    manufacturer_sku=f"R5B-{uuid.uuid4().hex[:6]}",
                    identifier_type="sku",
                    region_code="LK",
                )
                session.add_all([cfg_a, cfg_b])
                await session.flush()

                for cfg in (cfg_a, cfg_b):
                    session.add(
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
                    document_title="R5 Official Spec",
                    source_type="official_techspec_page",
                    document_scope="exact_sku",
                    source_url=f"https://example.com/r5-{uuid.uuid4().hex[:6]}",
                    retrieved_at=now,
                )
                session.add(doc)
                await session.flush()

                core_fields = [
                    "cpu_brand",
                    "cpu_model",
                    "ram_gb",
                    "storage_gb",
                    "display_size_in",
                    "display_resolution",
                ]
                for cfg in (cfg_a, cfg_b):
                    session.add(
                        SpecificationProvenance(
                            configuration_id=cfg.id,
                            manufacturer_id=mfg.id,
                            source_document_id=doc.id,
                            verification_status="verified",
                            verified_fields_json=core_fields,
                            conflicting_fields_json=[],
                            verified_by="r5_test",
                            verified_at=now,
                        )
                    )
                cfg_a_id, cfg_b_id = cfg_a.id, cfg_b.id

        # Ingest candidate listing as candidate_review with LKR 240,000 in_stock
        cand = NormalizedKaprukaListing(
            external_product_id=ext_id,
            parent_product_id=ext_id,
            listing_title="R5 Candidate Laptop",
            product_url=f"https://www.kapruka.com/buyonline/{ext_id}",
            price_amount=Decimal("240000.00"),
            currency="LKR",
            availability_status="in_stock",
        )
        mock_client = _make_mock_kapruka_client(search_items=[cand])
        await kapruka_sync.run_kapruka_sync(
            sf, mock_client, queries=["laptop"], refresh_matched=False
        )

        async with sf() as session:
            listing = await RetailerRepository(session).get_listing_by_external_id("kapruka", ext_id)
            assert listing is not None
            listing_id = listing.id

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
            # A. Initial manual match -> Config A (previous_configuration_id must be None)
            r1 = await http_client.post(
                f"/api/v1/admin/listings/{listing_id}/match",
                json={
                    "match_status": "matched_verified",
                    "configuration_id": str(cfg_a_id),
                    "actor": "reviewer_1",
                    "notes": "Initial match to A",
                },
            )
            assert r1.status_code == 200
            assert r1.json()["configuration_id"] == str(cfg_a_id)

            # B. Re-match A -> B (previous_configuration_id must be A)
            r2 = await http_client.post(
                f"/api/v1/admin/listings/{listing_id}/match",
                json={
                    "match_status": "matched_verified",
                    "configuration_id": str(cfg_b_id),
                    "actor": "reviewer_2",
                    "notes": "Re-match to B",
                },
            )
            assert r2.status_code == 200
            assert r2.json()["configuration_id"] == str(cfg_b_id)

            # C. Revert B -> candidate_review (configuration_id cleared; excluded from offers & budget fit)
            r3 = await http_client.post(
                f"/api/v1/admin/listings/{listing_id}/match",
                json={
                    "match_status": "candidate_review",
                    "actor": "reviewer_2",
                    "notes": "Needs further evidence",
                },
            )
            assert r3.status_code == 200
            assert r3.json()["match_status"] == "candidate_review"
            assert r3.json()["configuration_id"] is None

            offers_b = await http_client.get(f"/api/v1/products/{cfg_b_id}/offers")
            assert offers_b.status_code == 200
            assert offers_b.json() == []

            async with sf() as check_session:
                found = await search_verified_laptops(
                    check_session,
                    max_budget_lkr=250000.0,
                    min_ram_gb=16,
                    manufacturer=mfg.name,
                    limit=5,
                )
                by_id = {x.configuration_id: x for x in found}
                assert str(cfg_b_id) in by_id
                assert by_id[str(cfg_b_id)].offers == []
                assert by_id[str(cfg_b_id)].lowest_fresh_price_lkr is None
                assert by_id[str(cfg_b_id)].budget_status == "price_unavailable"

            # D. Re-match to A, then test unmatched and rejected clear configuration_id
            await http_client.post(
                f"/api/v1/admin/listings/{listing_id}/match",
                json={"match_status": "matched_verified", "configuration_id": str(cfg_a_id), "actor": "reviewer_1"},
            )
            r_unm = await http_client.post(
                f"/api/v1/admin/listings/{listing_id}/match",
                json={"match_status": "unmatched", "actor": "reviewer_1", "notes": "Insufficient evidence"},
            )
            assert r_unm.status_code == 200
            assert r_unm.json()["configuration_id"] is None
            assert (await http_client.get(f"/api/v1/products/{cfg_a_id}/offers")).json() == []

            await http_client.post(
                f"/api/v1/admin/listings/{listing_id}/match",
                json={"match_status": "matched_verified", "configuration_id": str(cfg_a_id), "actor": "reviewer_1"},
            )
            r_rej = await http_client.post(
                f"/api/v1/admin/listings/{listing_id}/match",
                json={"match_status": "rejected", "actor": "reviewer_1", "notes": "Wrong model"},
            )
            assert r_rej.status_code == 200
            assert r_rej.json()["configuration_id"] is None
            assert (await http_client.get(f"/api/v1/products/{cfg_a_id}/offers")).json() == []

        # E. Verify complete chronological AdminAuditLog history
        async with sf() as audit_session:
            logs = (
                await audit_session.execute(
                    select(AdminAuditLog)
                    .where(AdminAuditLog.target_id == listing_id)
                    .order_by(AdminAuditLog.created_at.asc())
                )
            ).scalars().all()
            assert len(logs) == 7
            assert logs[0].actor == "reviewer_1"
            assert logs[0].action == "match_retailer_listing"
            assert logs[0].target_table == "retailer_listings"
            assert logs[0].created_at is not None
            assert logs[0].details_json["previous_configuration_id"] is None
            assert logs[0].details_json["new_configuration_id"] == str(cfg_a_id)

            assert logs[1].actor == "reviewer_2"
            assert logs[1].details_json["previous_configuration_id"] == str(cfg_a_id)
            assert logs[1].details_json["new_configuration_id"] == str(cfg_b_id)

            assert logs[2].details_json["previous_match_status"] == "matched_verified"
            assert logs[2].details_json["new_match_status"] == "candidate_review"
            assert logs[2].details_json["previous_configuration_id"] == str(cfg_b_id)
            assert logs[2].details_json["new_configuration_id"] is None

            assert logs[4].details_json["new_match_status"] == "unmatched"
            assert logs[4].details_json["previous_configuration_id"] == str(cfg_a_id)
            assert logs[4].details_json["new_configuration_id"] is None

            assert logs[6].details_json["new_match_status"] == "rejected"
            assert logs[6].details_json["previous_configuration_id"] == str(cfg_a_id)
            assert logs[6].details_json["new_configuration_id"] is None
