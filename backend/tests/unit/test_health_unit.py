"""Isolated unit tests for FastAPI startup and /api/v1/health."""

from collections.abc import AsyncGenerator
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.db.session import get_db
from app.main import create_app


def _make_test_settings() -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="test",
        POSTGRES_HOST="localhost",
        POSTGRES_PORT=5432,
        POSTGRES_USER="postgres",
        POSTGRES_PASSWORD="unit-test-password",
        POSTGRES_DB="recosmart_test",
    )


class _ScalarResult:
    def __init__(self, value: bool) -> None:
        self._value = value

    def scalar(self) -> bool:
        return self._value


class _FakeAsyncSession:
    def __init__(self, *, enabled: bool = False, available: bool = False, fail: bool = False) -> None:
        self._enabled = enabled
        self._available = available
        self._fail = fail
        self._calls = 0

    async def execute(self, _statement: object) -> _ScalarResult:
        if self._fail:
            raise OperationalError("SELECT 1", {}, Exception("sensitive-internal-detail"))
        self._calls += 1
        if self._calls == 1:
            return _ScalarResult(True)
        if self._calls == 2:
            return _ScalarResult(self._enabled)
        return _ScalarResult(self._available)


@pytest.mark.asyncio
async def test_health_reports_pgvector_not_installed() -> None:
    """Health endpoint should report 200 OK and pgvector=not_installed when absent."""
    app = create_app(_make_test_settings())

    async def _override_db() -> AsyncGenerator[_FakeAsyncSession, None]:
        yield _FakeAsyncSession(enabled=False, available=False)

    app.dependency_overrides[get_db] = _override_db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "running"
    assert body["database"] == "connected"
    assert body["pgvector"] == "not_installed"


@pytest.mark.asyncio
async def test_health_reports_pgvector_enabled() -> None:
    """Health endpoint should report pgvector=enabled when extension is active."""
    app = create_app(_make_test_settings())

    async def _override_db() -> AsyncGenerator[_FakeAsyncSession, None]:
        yield _FakeAsyncSession(enabled=True, available=True)

    app.dependency_overrides[get_db] = _override_db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["pgvector"] == "enabled"


@pytest.mark.asyncio
async def test_health_handles_db_failure_without_leaking_details() -> None:
    """Database failure should return 503 degraded without exposing credentials or exceptions."""
    app = create_app(_make_test_settings())

    async def _override_db() -> AsyncGenerator[_FakeAsyncSession, None]:
        yield _FakeAsyncSession(fail=True)

    app.dependency_overrides[get_db] = _override_db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/health")

    assert response.status_code == 503
    body = response.json()
    assert body == {
        "status": "degraded",
        "app": "running",
        "database": "unavailable",
        "pgvector": "unknown",
        "detail": "Database connectivity check failed.",
    }
    assert "sensitive-internal-detail" not in response.text
    assert "unit-test-password" not in response.text


@pytest.mark.asyncio
async def test_app_lifespan_initializes_and_disposes_engine() -> None:
    """FastAPI lifespan should create and dispose the async engine cleanly."""
    app = create_app(_make_test_settings())
    async with app.router.lifespan_context(app):
        assert hasattr(app.state, "engine")
        assert hasattr(app.state, "session_factory")
        assert isinstance(app.state.settings, Settings)
        assert not isinstance(app.state.engine, MagicMock)
