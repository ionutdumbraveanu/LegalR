"""Local filesystem and SQLite adapters implementing KnowledgeStore & RegistryStore."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from legalr.config import DATA_DIR, get_settings, resolve_repo_path
from legalr.storage.base import KnowledgeDocument, MatterRecord

_TOKEN_RE = re.compile(r"[a-zA-ZăâîșțĂÂÎȘȚ0-9_]{2,}")


def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text)]


class LocalKnowledgeStore:
    """Deterministic local index over data/{playbooks,templates,compliance_checklists,precedents}."""

    _CATEGORY_DIRS = {
        "playbook": "playbooks",
        "template": "templates",
        "checklist": "compliance_checklists",
        "precedent": "precedents",
    }

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or DATA_DIR

    def _load_all(self, category: str | None = None) -> list[KnowledgeDocument]:
        docs: list[KnowledgeDocument] = []
        categories = (
            {category: self._CATEGORY_DIRS[category]}
            if category and category in self._CATEGORY_DIRS
            else self._CATEGORY_DIRS
        )
        for cat_name, folder in categories.items():
            base = self.data_dir / folder
            if not base.exists():
                continue
            for file_path in sorted(base.rglob("*")):
                if not file_path.is_file() or file_path.suffix.lower() not in {
                    ".yaml",
                    ".yml",
                    ".md",
                    ".txt",
                    ".json",
                }:
                    continue
                content = file_path.read_text(encoding="utf-8", errors="replace")
                first_line = next(
                    (ln.strip("# ").strip() for ln in content.splitlines() if ln.strip()),
                    file_path.stem,
                )
                docs.append(
                    KnowledgeDocument(
                        doc_id=file_path.stem,
                        category=cat_name,
                        title=first_line[:120],
                        content=content,
                        source_path=str(file_path),
                    )
                )
        return docs

    def search(
        self,
        query: str,
        *,
        category: str | None = None,
        top_k: int = 5,
    ) -> list[KnowledgeDocument]:
        """Score documents deterministically using token overlap & phrase bonus."""
        docs = self._load_all(category=category)
        if not query.strip():
            return docs[:top_k]

        q_tokens = set(_tokenize(query))
        q_lower = query.lower().strip()
        scored: list[KnowledgeDocument] = []

        for doc in docs:
            haystack = f"{doc.doc_id} {doc.title} {doc.content}".lower()
            doc_tokens = set(_tokenize(haystack))
            overlap = len(q_tokens & doc_tokens)
            phrase_bonus = 3.0 if q_lower in haystack else 0.0
            title_bonus = 1.5 * len(q_tokens & set(_tokenize(f"{doc.doc_id} {doc.title}")))
            score = float(overlap) + phrase_bonus + title_bonus
            if score > 0:
                doc.score = round(score, 2)
                scored.append(doc)

        scored.sort(key=lambda d: d.score, reverse=True)
        return scored[:top_k]

    def get_by_id(self, doc_id: str) -> KnowledgeDocument | None:
        """Retrieve a single knowledge asset by stem ID."""
        for doc in self._load_all():
            if doc.doc_id == doc_id:
                return doc
        return None


class SQLiteRegistryStore:
    """SQLite-backed matter registry for deterministic intake and conflict checks."""

    def __init__(self, db_path: Path | None = None) -> None:
        default_path = resolve_repo_path(get_settings().storage.registry_db_path)
        self.db_path = db_path or default_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS matters (
                    matter_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    client_name TEXT NOT NULL,
                    counterparties_json TEXT NOT NULL,
                    matter_type TEXT NOT NULL,
                    persona TEXT NOT NULL,
                    language TEXT NOT NULL,
                    jurisdiction TEXT NOT NULL,
                    risk_tier TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT ''
                )
                """
            )

    def _row_to_record(self, row: sqlite3.Row) -> MatterRecord:
        return MatterRecord(
            matter_id=row["matter_id"],
            title=row["title"],
            client_name=row["client_name"],
            counterparties=json.loads(row["counterparties_json"]),
            matter_type=row["matter_type"],
            persona=row["persona"],
            language=row["language"],
            jurisdiction=row["jurisdiction"],
            risk_tier=row["risk_tier"],
            status=row["status"],
            created_at=row["created_at"],
            notes=row["notes"],
        )

    def register_matter(self, record: MatterRecord) -> MatterRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO matters (
                    matter_id, title, client_name, counterparties_json,
                    matter_type, persona, language, jurisdiction,
                    risk_tier, status, created_at, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.matter_id,
                    record.title,
                    record.client_name,
                    json.dumps(record.counterparties, ensure_ascii=False),
                    record.matter_type,
                    record.persona,
                    record.language,
                    record.jurisdiction,
                    record.risk_tier,
                    record.status,
                    record.created_at,
                    record.notes,
                ),
            )
        return record

    def list_matters(self) -> list[MatterRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM matters ORDER BY created_at DESC").fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_matter(self, matter_id: str) -> MatterRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM matters WHERE matter_id = ?", (matter_id,)
            ).fetchone()
        return self._row_to_record(row) if row else None
