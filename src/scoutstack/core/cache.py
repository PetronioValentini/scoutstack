"""Local SQLite WAL + FTS5 cache for transcripts, search results, and tool audits."""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

_FTS_TOKEN_RE = re.compile(r"\w+")


class LocalCache:
    """Thread-safe SQLite cache using WAL mode and FTS5 transcript indexing."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    @contextlib.contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Open a SQLite connection, commit/rollback on exit, and always close it."""
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_cache (
                    namespace TEXT NOT NULL,
                    cache_key TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    PRIMARY KEY (namespace, cache_key)
                );

                CREATE INDEX IF NOT EXISTS idx_kv_expires
                    ON kv_cache (expires_at);

                CREATE TABLE IF NOT EXISTS transcripts (
                    video_id TEXT PRIMARY KEY,
                    language TEXT,
                    source TEXT NOT NULL,
                    snippets_json TEXT NOT NULL,
                    full_text TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS transcripts_fts USING fts5(
                    video_id UNINDEXED,
                    full_text,
                    tokenize = 'unicode61'
                );
                """
            )
        self.prune_expired()

    def prune_expired(self) -> dict[str, int]:
        """Remove expired KV and transcript entries safely without SQLite parameter limits."""
        now = time.time()
        with self._lock, self._connection() as conn:
            kv_deleted = conn.execute(
                "DELETE FROM kv_cache WHERE expires_at <= ?",
                (now,),
            ).rowcount
            conn.execute(
                """
                DELETE FROM transcripts_fts
                WHERE video_id IN (SELECT video_id FROM transcripts WHERE expires_at <= ?)
                """,
                (now,),
            )
            tr_deleted = conn.execute(
                "DELETE FROM transcripts WHERE expires_at <= ?",
                (now,),
            ).rowcount
            return {"kv_pruned": max(0, kv_deleted), "transcripts_pruned": max(0, tr_deleted)}

    def get_json(self, namespace: str, key: str) -> Any | None:
        """Retrieve a non-expired JSON value from the key-value cache."""
        now = time.time()
        with self._lock, self._connection() as conn:
            row = conn.execute(
                """
                SELECT payload_json, expires_at
                FROM kv_cache
                WHERE namespace = ? AND cache_key = ?
                """,
                (namespace, key),
            ).fetchone()
            if row is None:
                return None
            if float(row["expires_at"]) <= now:
                conn.execute(
                    "DELETE FROM kv_cache WHERE namespace = ? AND cache_key = ?",
                    (namespace, key),
                )
                return None
            return json.loads(row["payload_json"])

    def set_json(self, namespace: str, key: str, value: Any, ttl_seconds: int) -> None:
        """Store a JSON-serializable payload with a TTL in seconds."""
        now = time.time()
        expires_at = now + ttl_seconds
        payload = json.dumps(value, ensure_ascii=False)
        with self._lock, self._connection() as conn:
            conn.execute(
                """
                INSERT INTO kv_cache (namespace, cache_key, payload_json, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(namespace, cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (namespace, key, payload, now, expires_at),
            )

    def get_transcript(self, video_id: str) -> dict[str, Any] | None:
        """Fetch a cached transcript record if present and unexpired."""
        now = time.time()
        with self._lock, self._connection() as conn:
            row = conn.execute(
                """
                SELECT video_id, language, source, snippets_json, expires_at
                FROM transcripts
                WHERE video_id = ?
                """,
                (video_id,),
            ).fetchone()
            if row is None:
                return None
            if float(row["expires_at"]) <= now:
                conn.execute("DELETE FROM transcripts WHERE video_id = ?", (video_id,))
                conn.execute("DELETE FROM transcripts_fts WHERE video_id = ?", (video_id,))
                return None
            return {
                "video_id": row["video_id"],
                "language": row["language"],
                "source": row["source"],
                "snippets": json.loads(row["snippets_json"]),
            }

    def set_transcript(
        self,
        video_id: str,
        language: str | None,
        source: str,
        snippets: list[dict[str, Any]],
        ttl_seconds: int,
    ) -> None:
        """Cache a transcript and index its full text in FTS5."""
        now = time.time()
        expires_at = now + ttl_seconds
        snippets_json = json.dumps(snippets, ensure_ascii=False)
        full_text = " ".join(str(s.get("text", "")).strip() for s in snippets if s.get("text"))

        with self._lock, self._connection() as conn:
            conn.execute(
                """
                INSERT INTO transcripts (
                    video_id, language, source, snippets_json, full_text, created_at, expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_id) DO UPDATE SET
                    language = excluded.language,
                    source = excluded.source,
                    snippets_json = excluded.snippets_json,
                    full_text = excluded.full_text,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (video_id, language, source, snippets_json, full_text, now, expires_at),
            )
            conn.execute("DELETE FROM transcripts_fts WHERE video_id = ?", (video_id,))
            conn.execute(
                "INSERT INTO transcripts_fts (video_id, full_text) VALUES (?, ?)",
                (video_id, full_text),
            )

    def search_cached_transcripts(self, query: str, limit: int = 10) -> list[dict[str, str]]:
        """Run a sanitized FTS5 search over unexpired locally cached video transcripts."""
        tokens = _FTS_TOKEN_RE.findall(query or "")
        if not tokens:
            return []
        safe_query = " ".join(f'"{tok}"' for tok in tokens[:12])
        now = time.time()
        try:
            with self._lock, self._connection() as conn:
                rows = conn.execute(
                    """
                    SELECT
                        transcripts_fts.video_id AS video_id,
                        snippet(transcripts_fts, 1, '[', ']', '...', 24) AS excerpt
                    FROM transcripts_fts
                    INNER JOIN transcripts t
                        ON t.video_id = transcripts_fts.video_id
                    WHERE transcripts_fts MATCH ?
                        AND t.expires_at > ?
                    ORDER BY bm25(transcripts_fts)
                    LIMIT ?
                    """,
                    (safe_query, now, limit),
                ).fetchall()
                return [{"video_id": row["video_id"], "excerpt": row["excerpt"]} for row in rows]
        except sqlite3.OperationalError:
            return []

    def stats(self) -> dict[str, int]:
        """Return counts of cached entries for diagnostics."""
        with self._lock, self._connection() as conn:
            kv_count = int(conn.execute("SELECT COUNT(*) FROM kv_cache").fetchone()[0])
            tr_count = int(conn.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0])
            return {"kv_entries": kv_count, "cached_transcripts": tr_count}
