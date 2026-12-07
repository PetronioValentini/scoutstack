"""Tests for SQLite WAL + FTS5 LocalCache."""

from __future__ import annotations

import time
from pathlib import Path

from scoutstack.core.cache import LocalCache


def test_kv_cache_roundtrip_and_expiration(tmp_path: Path) -> None:
    cache = LocalCache(tmp_path / "cache.db")
    cache.set_json("yt_search", "3d-gen", {"hits": 3}, ttl_seconds=60)
    assert cache.get_json("yt_search", "3d-gen") == {"hits": 3}

    cache.set_json("yt_search", "expired", {"hits": 1}, ttl_seconds=0)
    time.sleep(0.02)
    assert cache.get_json("yt_search", "expired") is None


def test_transcript_cache_and_fts5_search(tmp_path: Path) -> None:
    cache = LocalCache(tmp_path / "cache.db")
    snippets = [
        {
            "start": 12.0,
            "duration": 4.0,
            "text": "Hunyuan3D generates high quality meshes locally using 12GB VRAM.",
            "timestamp_url": "https://www.youtube.com/watch?v=abc12345678&t=12s",
        },
        {
            "start": 45.0,
            "duration": 5.0,
            "text": "Notice the Apache 2.0 license allows commercial usage.",
            "timestamp_url": "https://www.youtube.com/watch?v=abc12345678&t=45s",
        },
    ]
    cache.set_transcript("abc12345678", "en", "youtube-transcript-api", snippets, ttl_seconds=3600)

    loaded = cache.get_transcript("abc12345678")
    assert loaded is not None
    assert loaded["language"] == "en"
    assert len(loaded["snippets"]) == 2

    matches = cache.search_cached_transcripts("Hunyuan3D VRAM")
    assert len(matches) == 1
    assert matches[0]["video_id"] == "abc12345678"
    assert "VRAM" in matches[0]["excerpt"]

    stats = cache.stats()
    assert stats["cached_transcripts"] == 1


def test_prune_expired_removes_stale_entries(tmp_path: Path) -> None:
    cache = LocalCache(tmp_path / "cache.db")
    cache.set_json("ns", "stale", {"ok": False}, ttl_seconds=0)
    cache.set_json("ns", "fresh", {"ok": True}, ttl_seconds=60)
    cache.set_transcript(
        "expiredVid1",
        "en",
        "youtube-transcript-api",
        [
            {
                "start": 0.0,
                "duration": 1.0,
                "text": "old",
                "timestamp_url": "https://youtu.be/expiredVid1",
            }
        ],
        ttl_seconds=0,
    )
    time.sleep(0.02)

    pruned = cache.prune_expired()
    assert pruned["kv_pruned"] >= 1
    assert pruned["transcripts_pruned"] == 1
    assert cache.get_json("ns", "fresh") == {"ok": True}
    assert cache.search_cached_transcripts("old") == []


def test_fts5_handles_unicode_and_malformed_queries_safely(tmp_path: Path) -> None:
    cache = LocalCache(tmp_path / "cache.db")
    cache.set_transcript(
        "ptVid000001",
        "pt",
        "youtube-transcript-api",
        [
            {
                "start": 4.0,
                "duration": 3.0,
                "text": "Otimização de geração de malhas 3D com licença aberta.",
                "timestamp_url": "https://www.youtube.com/watch?v=ptVid000001&t=4s",
            }
        ],
        ttl_seconds=3600,
    )
    matches = cache.search_cached_transcripts("Otimização geração")
    assert len(matches) == 1
    assert matches[0]["video_id"] == "ptVid000001"
    assert cache.search_cached_transcripts('""') == []
    assert cache.search_cached_transcripts("--- !!!") == []


def test_fts5_excludes_expired_transcripts_without_manual_prune(tmp_path: Path) -> None:
    cache = LocalCache(tmp_path / "cache.db")
    cache.set_transcript(
        "expVid00001",
        "en",
        "youtube-transcript-api",
        [
            {
                "start": 0.0,
                "duration": 2.0,
                "text": "ephemeral quantum token",
                "timestamp_url": "https://youtu.be/expVid00001",
            }
        ],
        ttl_seconds=0,
    )
    time.sleep(0.02)
    assert cache.search_cached_transcripts("ephemeral quantum") == []
