"""Unit tests for provider-independent LLM factory, secrets, and error detection."""

from __future__ import annotations

import httpx
import pytest
from langchain_core.tools import tool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from pydantic import SecretStr

from app.agent.llm import (
    LLMConfigurationError,
    build_provider_chain,
    create_chat_model,
    extract_retry_after_seconds,
    is_transient_provider_error,
)
from app.core.config import Settings


def _make_settings(**overrides) -> Settings:
    defaults = {
        "POSTGRES_HOST": "localhost",
        "POSTGRES_PORT": 5432,
        "POSTGRES_USER": "postgres",
        "POSTGRES_PASSWORD": SecretStr("test-only-password"),
        "POSTGRES_DB": "recosmart_test",
    }
    defaults.update(overrides)
    return Settings.model_construct(**defaults)


def test_create_chat_model_none_and_invalid_provider() -> None:
    s = _make_settings()
    assert create_chat_model("none", s) is None
    with pytest.raises(LLMConfigurationError, match="Unsupported"):
        create_chat_model("unknown_provider", s)


def test_create_chat_model_requires_api_keys() -> None:
    s = _make_settings(GEMINI_API_KEY=None, GROQ_API_KEY=None)
    with pytest.raises(LLMConfigurationError, match="GEMINI_API_KEY"):
        create_chat_model("gemini", s)
    with pytest.raises(LLMConfigurationError, match="GROQ_API_KEY"):
        create_chat_model("groq", s)


def test_create_chat_model_gemini_and_groq_with_tool_binding() -> None:
    s = _make_settings(
        LLM_PRIMARY_PROVIDER="gemini",
        LLM_SECONDARY_PROVIDER="groq",
        GEMINI_API_KEY=SecretStr("dummy-gemini-key"),
        GROQ_API_KEY=SecretStr("dummy-groq-key"),
    )
    chain = build_provider_chain(s)
    assert [c.provider for c in chain] == ["gemini", "groq"]
    assert isinstance(chain[0].chat_model, ChatGoogleGenerativeAI)
    assert isinstance(chain[1].chat_model, ChatGroq)

    @tool("ping")
    def ping_tool(x: str) -> str:
        """Ping tool."""
        return x

    # Verify bind_tools succeeds cleanly without making live API calls
    assert chain[0].chat_model.bind_tools([ping_tool]) is not None
    assert chain[1].chat_model.bind_tools([ping_tool]) is not None


def test_build_provider_chain_skips_unconfigured_providers() -> None:
    s = _make_settings(
        LLM_PRIMARY_PROVIDER="gemini",
        LLM_SECONDARY_PROVIDER="groq",
        GEMINI_API_KEY=None,
        GROQ_API_KEY=SecretStr("dummy-groq-key"),
    )
    chain = build_provider_chain(s)
    assert [c.provider for c in chain] == ["groq"]


def test_transient_error_classification_and_retry_after() -> None:
    req = httpx.Request("POST", "https://api.example.com/v1/chat")
    resp_429 = httpx.Response(429, headers={"Retry-After": "12"}, request=req)
    err_429 = httpx.HTTPStatusError("429 Too Many Requests", request=req, response=resp_429)
    assert is_transient_provider_error(err_429) is True
    assert extract_retry_after_seconds(err_429) == 12.0

    resp_503 = httpx.Response(503, request=req)
    err_503 = httpx.HTTPStatusError("503 Service Unavailable", request=req, response=resp_503)
    assert is_transient_provider_error(err_503) is True
    assert is_transient_provider_error(TimeoutError("request timed out")) is True
    assert is_transient_provider_error(ValueError("bad schema")) is False
