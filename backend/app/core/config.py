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
