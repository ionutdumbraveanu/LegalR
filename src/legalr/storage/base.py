"""Protocol definitions for pluggable RAG/knowledge and matter-registry backends."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(slots=True)
class KnowledgeDocument:
    """Normalized document snippet returned by a KnowledgeStore."""

    doc_id: str
    category: str  # "playbook" | "template" | "checklist" | "precedent"
    title: str
    content: str
    source_path: str
    score: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class MatterRecord:
    """Structured legal matter stored in the registry."""

    matter_id: str
    title: str
    client_name: str
    counterparties: list[str]
    matter_type: str
    persona: str
    language: str
    jurisdiction: str
    risk_tier: str
    status: str
    created_at: str
    notes: str = ""


class KnowledgeStore(Protocol):
    """Pluggable interface for local RAG (dev) or Vertex AI RAG / GCS (prod)."""

    def search(
        self,
        query: str,
        *,
        category: str | None = None,
        top_k: int = 5,
    ) -> list[KnowledgeDocument]:
        """Search playbooks, checklists, templates, or precedents."""
        ...

    def get_by_id(self, doc_id: str) -> KnowledgeDocument | None:
        """Retrieve a specific knowledge asset by ID."""
        ...


class RegistryStore(Protocol):
    """Pluggable interface for matter registration and conflict screening."""

    def register_matter(self, record: MatterRecord) -> MatterRecord:
        """Persist a new matter record."""
        ...

    def list_matters(self) -> list[MatterRecord]:
        """List all registered matters."""
        ...

    def get_matter(self, matter_id: str) -> MatterRecord | None:
        """Fetch a matter by ID."""
        ...
