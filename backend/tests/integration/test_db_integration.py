"""Genuine PostgreSQL integration tests using the recosmart_test database."""

from collections.abc import AsyncGenerator

import httpx
import pytest
from sqlalchemy import text

from app.core.config import DEFAULT_ENV_FILE, Settings
from app.db.session import create_engine_from_settings, create_session_factory, get_db
from app.main import create_app


def _load_test_db_settings() -> Settings | None:
    if not DEFAULT_ENV_FILE.exists():
        return None
    settings = Settings()  # type: ignore[call-arg]
    return settings


@pytest.mark.asyncio
async def test_live_postgres_test_db_health() -> None:
    """Verify real asyncpg connectivity to recosmart_test and pgvector status."""
    settings = _load_test_db_settings()
    if settings is None:
        pytest.skip("backend/.env not configured yet; skipping live PostgreSQL test.")

    engine = create_engine_from_settings(settings, database_name=settings.POSTGRES_TEST_DB)
    session_factory = create_session_factory(engine)
    app = create_app(settings)

    async def _override_db() -> AsyncGenerator:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with session_factory() as session:
            db_name = (await session.execute(text("SELECT current_database()"))).scalar()
            assert db_name == settings.POSTGRES_TEST_DB

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/api/v1/health")

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["database"] == "connected"
        assert body["pgvector"] in {"not_installed", "available_not_enabled", "enabled"}
    finally:
        await engine.dispose()
