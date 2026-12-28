"""SQLite-backed UI metadata store for LegalR web chat sessions."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


class SQLiteWebSessionStore:
    """Persists web UI conversation metadata (titles, messages, HITL state) in SQLite."""

    def __init__(self, db_path: Path | str) -> None:
        self._raw_path = str(db_path)
        self._is_memory = self._raw_path in ("", ":memory:")
        self._memory_conn: sqlite3.Connection | None = None

        if not self._is_memory:
            path_obj = Path(self._raw_path)
            path_obj.parent.mkdir(parents=True, exist_ok=True)
            self._raw_path = str(path_obj)

        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self._is_memory:
            if self._memory_conn is None:
                self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._memory_conn.row_factory = sqlite3.Row
            return self._memory_conn

        conn = sqlite3.connect(self._raw_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS web_sessions_meta (
                        session_id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        messages_json TEXT NOT NULL,
                        pending_hitl_json TEXT
                    )
                    """
                )
        finally:
            if not self._is_memory:
                conn.close()

    @staticmethod
    def _row_to_meta(row: sqlite3.Row) -> dict[str, Any]:
        pending_raw = row["pending_hitl_json"]
        return {
            "session_id": row["session_id"],
            "title": row["title"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "messages": json.loads(row["messages_json"]),
            "pending_hitl": json.loads(pending_raw) if pending_raw else None,
        }

    def list_sessions(self) -> list[dict[str, Any]]:
        """Return all sessions ordered by most recently updated first."""
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT session_id, title, created_at, updated_at, messages_json, pending_hitl_json
                FROM web_sessions_meta
                ORDER BY updated_at DESC
                """
            ).fetchall()
            return [self._row_to_meta(row) for row in rows]
        finally:
            if not self._is_memory:
                conn.close()

    def get(self, session_id: str) -> dict[str, Any] | None:
        """Fetch a single session's UI metadata by ID."""
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT session_id, title, created_at, updated_at, messages_json, pending_hitl_json
                FROM web_sessions_meta
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()
            return self._row_to_meta(row) if row else None
        finally:
            if not self._is_memory:
                conn.close()

    def exists(self, session_id: str) -> bool:
        """Return True if the session exists in metadata storage."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT 1 FROM web_sessions_meta WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return row is not None
        finally:
            if not self._is_memory:
                conn.close()

    def upsert(self, meta: dict[str, Any]) -> None:
        """Insert or update a session's UI metadata."""
        messages_json = json.dumps(meta.get("messages", []), ensure_ascii=False, default=str)
        pending_hitl = meta.get("pending_hitl")
        pending_hitl_json = (
            json.dumps(pending_hitl, ensure_ascii=False, default=str)
            if pending_hitl is not None
            else None
        )
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO web_sessions_meta (
                        session_id, title, created_at, updated_at, messages_json, pending_hitl_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        meta["session_id"],
                        meta["title"],
                        meta["created_at"],
                        meta["updated_at"],
                        messages_json,
                        pending_hitl_json,
                    ),
                )
        finally:
            if not self._is_memory:
                conn.close()

    def delete(self, session_id: str) -> bool:
        """Delete a session's UI metadata; returns True if a row was removed."""
        conn = self._connect()
        try:
            with conn:
                cur = conn.execute(
                    "DELETE FROM web_sessions_meta WHERE session_id = ?",
                    (session_id,),
                )
                return cur.rowcount > 0
        finally:
            if not self._is_memory:
                conn.close()
