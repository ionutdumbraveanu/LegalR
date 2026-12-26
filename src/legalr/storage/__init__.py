"""Storage abstractions and local adapters for LegalR."""

from legalr.storage.base import KnowledgeDocument, KnowledgeStore, MatterRecord, RegistryStore
from legalr.storage.local_store import LocalKnowledgeStore, SQLiteRegistryStore

__all__ = [
    "KnowledgeDocument",
    "KnowledgeStore",
    "LocalKnowledgeStore",
    "MatterRecord",
    "RegistryStore",
    "SQLiteRegistryStore",
]
