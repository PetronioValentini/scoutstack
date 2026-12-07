"""Environment-driven runtime configuration for ScoutStack."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_cache_dir

from scoutstack import __version__

USER_AGENT = f"scoutstack-mcp/{__version__}"


def _parse_float_env(name: str, default: float, *, minimum: float = 1.0) -> float:
    raw = os.getenv(name)
    if not raw or not raw.strip():
        return default
    try:
        return max(minimum, float(raw.strip()))
    except ValueError:
        return default


def _parse_int_env(name: str, default: int, *, minimum: int = 1, maximum: int = 32) -> int:
    raw = os.getenv(name)
    if not raw or not raw.strip():
        return default
    try:
        return max(minimum, min(maximum, int(raw.strip())))
    except ValueError:
        return default


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings with zero-API-key defaults and optional upgrades."""

    cache_db_path: Path
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    github_token: str | None = None
    hf_token: str | None = None
    http_timeout_seconds: float = 20.0
    max_concurrency: int = 6
    search_cache_ttl_seconds: int = 6 * 3600
    audit_cache_ttl_seconds: int = 12 * 3600
    transcript_cache_ttl_seconds: int = 14 * 24 * 3600

    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def has_github_token(self) -> bool:
        return bool(self.github_token)

    @property
    def has_hf_token(self) -> bool:
        return bool(self.hf_token)


def load_settings(cache_db_path: Path | None = None) -> Settings:
    """Load ScoutStack settings from environment variables safely."""
    if cache_db_path is None:
        env_cache = os.getenv("SCOUTSTACK_CACHE_DB")
        if env_cache and env_cache.strip():
            cache_db_path = Path(env_cache.strip()).expanduser()
        else:
            cache_dir = Path(user_cache_dir("scoutstack", appauthor=False))
            cache_db_path = cache_dir / "cache.db"

    return Settings(
        cache_db_path=cache_db_path,
        gemini_api_key=(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
        or None,
        gemini_model=(os.getenv("SCOUTSTACK_GEMINI_MODEL") or "gemini-2.5-flash").strip()
        or "gemini-2.5-flash",
        github_token=(os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip() or None,
        hf_token=(os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_HUB_TOKEN") or "").strip()
        or None,
        http_timeout_seconds=_parse_float_env("SCOUTSTACK_HTTP_TIMEOUT", 20.0, minimum=2.0),
        max_concurrency=_parse_int_env("SCOUTSTACK_MAX_CONCURRENCY", 6, minimum=1, maximum=24),
    )
