"""Environment-based application settings using Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    """Validated application and database configuration."""

    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    APP_NAME: str = "RecoSmart API"
    APP_ENV: Literal["development", "test", "production"] = "development"
    APP_DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"

    POSTGRES_HOST: str = Field(..., min_length=1)
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    POSTGRES_USER: str = Field(..., min_length=1)
    POSTGRES_PASSWORD: SecretStr = Field(...)
    POSTGRES_DB: str = Field(..., min_length=1)
    POSTGRES_TEST_DB: str = Field(default="recosmart_test", min_length=1)

    DB_ECHO: bool = False

    # Kapruka MCP (Read-Only Integration)
    KAPRUKA_MCP_ENDPOINT: str = Field(
        default="https://mcp.kapruka.com/mcp", min_length=1
    )
    KAPRUKA_MCP_TIMEOUT_SECONDS: float = Field(default=20.0, ge=1.0, le=120.0)
    KAPRUKA_MCP_MAX_REQUESTS_PER_MINUTE: int = Field(default=30, ge=1, le=60)
    KAPRUKA_FRESHNESS_THRESHOLD_HOURS: int = Field(default=24, ge=1, le=720)
    KAPRUKA_DETAIL_CACHE_TTL_SECONDS: int = Field(default=1800, ge=0, le=3600)

    # Free-Tier Multi-Provider LLM Integration (Defaults to deterministic fallback)
    LLM_PRIMARY_PROVIDER: Literal["none", "gemini", "groq"] = "none"
    LLM_SECONDARY_PROVIDER: Literal["none", "gemini", "groq"] = "none"
    LLM_GEMINI_MODEL: str = Field(default="gemini-2.5-flash-lite", min_length=1)
    LLM_GROQ_MODEL: str = Field(default="openai/gpt-oss-20b", min_length=1)
    LLM_TIMEOUT_SECONDS: float = Field(default=30.0, ge=5.0, le=120.0)
    LLM_MAX_OUTPUT_TOKENS: int = Field(default=600, ge=128, le=4096)
    LLM_MAX_HISTORY_MESSAGES: int = Field(default=8, ge=0, le=40)
    LLM_MAX_AGENT_ITERATIONS: int = Field(default=12, ge=2, le=20)
    GEMINI_API_KEY: SecretStr | None = None
    GROQ_API_KEY: SecretStr | None = None

    @field_validator("KAPRUKA_MCP_ENDPOINT")
    @classmethod
    def validate_mcp_endpoint(cls, value: str) -> str:
        """Ensure the MCP endpoint is a valid http/https URL."""
        cleaned = value.strip()
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("KAPRUKA_MCP_ENDPOINT must start with http:// or https://.")
        return cleaned

    @field_validator("POSTGRES_PASSWORD")
    @classmethod
    def validate_password_not_blank(cls, value: SecretStr) -> SecretStr:
        """Ensure the database password is not empty or whitespace."""
        if not value.get_secret_value().strip():
            raise ValueError("POSTGRES_PASSWORD must not be empty.")
        return value

    def build_async_database_url(self, database_name: str | None = None) -> URL:
        """Build a SQLAlchemy asyncpg URL without logging credentials."""
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD.get_secret_value(),
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=database_name or self.POSTGRES_DB,
        )

    @property
    def database_url(self) -> URL:
        """Primary asyncpg database URL."""
        return self.build_async_database_url(self.POSTGRES_DB)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings loaded from environment / .env."""
    return Settings()  # type: ignore[call-arg]
