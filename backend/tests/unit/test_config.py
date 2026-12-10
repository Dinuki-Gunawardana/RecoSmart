"""Tests for environment-based Pydantic Settings configuration."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_valid_configuration() -> None:
    """Settings should load valid values and build an asyncpg URL."""
    settings = Settings(
        _env_file=None,
        POSTGRES_HOST="localhost",
        POSTGRES_PORT=5432,
        POSTGRES_USER="postgres",
        POSTGRES_PASSWORD="local-test-password",
        POSTGRES_DB="recosmart",
        POSTGRES_TEST_DB="recosmart_test",
    )

    assert settings.APP_NAME == "RecoSmart API"
    assert settings.API_V1_PREFIX == "/api/v1"
    assert settings.database_url.drivername == "postgresql+asyncpg"
    assert settings.database_url.database == "recosmart"
    assert "local-test-password" not in repr(settings.POSTGRES_PASSWORD)


def test_settings_missing_required_fields_raises_validation_error() -> None:
    """Missing required PostgreSQL fields should raise Pydantic ValidationError."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None, POSTGRES_HOST="localhost")

    error_text = str(exc_info.value)
    assert "POSTGRES_USER" in error_text
    assert "POSTGRES_PASSWORD" in error_text
    assert "POSTGRES_DB" in error_text


def test_settings_blank_password_rejected() -> None:
    """Blank or whitespace-only passwords should be rejected."""
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD must not be empty"):
        Settings(
            _env_file=None,
            POSTGRES_HOST="localhost",
            POSTGRES_USER="postgres",
            POSTGRES_PASSWORD="   ",
            POSTGRES_DB="recosmart",
        )


def test_settings_invalid_port_rejected() -> None:
    """Ports outside 1..65535 should be rejected."""
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            POSTGRES_HOST="localhost",
            POSTGRES_PORT=70000,
            POSTGRES_USER="postgres",
            POSTGRES_PASSWORD="local-test-password",
            POSTGRES_DB="recosmart",
        )
