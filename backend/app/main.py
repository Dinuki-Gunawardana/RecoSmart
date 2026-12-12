"""FastAPI application factory and lifespan management."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.agent.llm import build_provider_chain
from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.db.session import create_engine_from_settings, create_session_factory
from app.integrations.kapruka_mcp.client import KaprukaMCPClient


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        active_settings = settings or get_settings()
        engine = create_engine_from_settings(active_settings)
        application.state.settings = active_settings
        application.state.engine = engine
        application.state.session_factory = create_session_factory(engine)
        application.state.llm_providers = build_provider_chain(active_settings)
        application.state.kapruka_client = KaprukaMCPClient(
            endpoint=active_settings.KAPRUKA_MCP_ENDPOINT,
            timeout_seconds=active_settings.KAPRUKA_MCP_TIMEOUT_SECONDS,
            max_requests_per_minute=active_settings.KAPRUKA_MCP_MAX_REQUESTS_PER_MINUTE,
            detail_cache_ttl_seconds=active_settings.KAPRUKA_DETAIL_CACHE_TTL_SECONDS,
        )
        try:
            yield
        finally:
            await engine.dispose()

    app_name = settings.APP_NAME if settings is not None else "RecoSmart API"
    api_prefix = settings.API_V1_PREFIX if settings is not None else "/api/v1"
    debug = settings.APP_DEBUG if settings is not None else False

    application = FastAPI(
        title=app_name,
        debug=debug,
        lifespan=lifespan,
    )
    application.include_router(api_v1_router, prefix=api_prefix)
    return application


app = create_app()
