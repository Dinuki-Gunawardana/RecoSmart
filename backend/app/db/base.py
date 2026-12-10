"""SQLAlchemy 2.x DeclarativeBase for future ORM models."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all RecoSmart SQLAlchemy ORM models."""
