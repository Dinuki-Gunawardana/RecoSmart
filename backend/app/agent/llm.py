"""Provider-independent LLM factory and transient-error classification."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq

from app.core.config import Settings

logger = logging.getLogger(__name__)

LLMProviderName = Literal["none", "gemini", "groq"]


class LLMConfigurationError(ValueError):
    """Raised when an LLM provider is invalid or missing required configuration."""


@dataclass(frozen=True)
class ConfiguredLLMProvider:
    """Validated chat model instance paired with its provider identifier."""

    provider: Literal["gemini", "groq"]
    model_name: str
    chat_model: BaseChatModel


def create_chat_model(
    provider: str,
    settings: Settings,
) -> ConfiguredLLMProvider | None:
    """Instantiate a BaseChatModel for 'none', 'gemini', or 'groq'."""
    normalized = provider.strip().lower()
    if normalized == "none":
        return None

    if normalized == "gemini":
        key = (
            settings.GEMINI_API_KEY.get_secret_value().strip()
            if settings.GEMINI_API_KEY is not None
            else ""
        )
        if not key:
            raise LLMConfigurationError(
                "GEMINI_API_KEY is required when LLM provider is 'gemini'."
            )
        model = ChatGoogleGenerativeAI(
            model=settings.LLM_GEMINI_MODEL,
            google_api_key=key,
            temperature=0.0,
            max_output_tokens=settings.LLM_MAX_OUTPUT_TOKENS,
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_retries=0,
        )
        return ConfiguredLLMProvider(
            provider="gemini",
            model_name=settings.LLM_GEMINI_MODEL,
            chat_model=model,
        )

    if normalized == "groq":
        key = (
            settings.GROQ_API_KEY.get_secret_value().strip()
            if settings.GROQ_API_KEY is not None
            else ""
        )
        if not key:
            raise LLMConfigurationError(
                "GROQ_API_KEY is required when LLM provider is 'groq'."
            )
        model = ChatGroq(
            model=settings.LLM_GROQ_MODEL,
            api_key=key,
            temperature=0.0,
            max_tokens=settings.LLM_MAX_OUTPUT_TOKENS,
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_retries=0,
        )
        return ConfiguredLLMProvider(
            provider="groq",
            model_name=settings.LLM_GROQ_MODEL,
            chat_model=model,
        )

    raise LLMConfigurationError(f"Unsupported LLM provider '{provider}'.")


def build_provider_chain(settings: Settings) -> list[ConfiguredLLMProvider]:
    """Build ordered [primary, secondary] providers, skipping unconfigured ones."""
    chain: list[ConfiguredLLMProvider] = []
    seen: set[str] = set()
    for raw_name in (settings.LLM_PRIMARY_PROVIDER, settings.LLM_SECONDARY_PROVIDER):
        name = raw_name.strip().lower()
        if name == "none" or name in seen:
            continue
        try:
            configured = create_chat_model(name, settings)
        except LLMConfigurationError as exc:
            logger.warning("Skipping LLM provider '%s': %s", name, exc)
            continue
        if configured is not None:
            chain.append(configured)
            seen.add(name)
    return chain


def extract_retry_after_seconds(exc: Exception) -> float | None:
    """Extract Retry-After header in seconds if attached to an HTTP error."""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None)
    if headers is None:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def is_transient_provider_error(exc: Exception) -> bool:
    """Return True for 429, 503, timeout, or connection failures warranting failover."""
    if isinstance(
        exc,
        (
            TimeoutError,
            ConnectionError,
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.NetworkError,
        ),
    ):
        return True

    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        resp = getattr(exc, "response", None)
        status_code = getattr(resp, "status_code", None)
    if status_code in {429, 502, 503, 504}:
        return True

    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in (
            "429",
            "503",
            "rate limit",
            "rate_limit",
            "quota",
            "resource_exhausted",
            "service unavailable",
            "timed out",
            "timeout",
            "connection",
        )
    )
