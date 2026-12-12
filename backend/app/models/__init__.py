"""SQLAlchemy ORM models package — importing registers all tables on Base.metadata."""

from app.models.admin import AdminAuditLog
from app.models.catalog import (
    Manufacturer,
    ProductConfiguration,
    ProductFamily,
    ProductSpecification,
)
from app.models.conversation import Conversation, ConversationTurn
from app.models.knowledge import ProductKnowledgeDocument
from app.models.provenance import ManufacturerSourceDocument, SpecificationProvenance
from app.models.retailer import PriceObservation, RetailerListing, SyncLog

__all__ = [
    "AdminAuditLog",
    "Conversation",
    "ConversationTurn",
    "Manufacturer",
    "ManufacturerSourceDocument",
    "PriceObservation",
    "ProductConfiguration",
    "ProductFamily",
    "ProductKnowledgeDocument",
    "ProductSpecification",
    "RetailerListing",
    "SpecificationProvenance",
    "SyncLog",
]
