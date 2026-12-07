"""Google deps.dev v3 zero-key package registry auditor (PyPI, npm, Cargo, Go)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from scoutstack.core.cache import LocalCache
from scoutstack.core.config import USER_AGENT, Settings
from scoutstack.core.http import get_with_retry
from scoutstack.core.models import (
    CompatibilityCheck,
    ProjectProfile,
    ToolCandidateAudit,
)
from scoutstack.core.scoring import evaluate_compatibility

_DEPS_DEV_API = "https://api.deps.dev/v3"

_SYSTEM_LANG = {
    "pypi": "Python",
    "npm": "JavaScript",
    "cargo": "Rust",
    "go": "Go",
}


async def audit_registry_package(
    ecosystem: str,
    package_name: str,
    *,
    settings: Settings,
    cache: LocalCache,
    client: httpx.AsyncClient,
    profile: ProjectProfile | None = None,
    mentioned_in_videos: list[str] | None = None,
) -> ToolCandidateAudit | None:
    """Audit a PyPI, npm, Cargo, or Go package via the public deps.dev v3 API."""
    eco = ecosystem.lower().strip()
    if eco not in _SYSTEM_LANG:
        return None

    pkg_clean = package_name.strip()
    if not pkg_clean:
        return None
    cache_key = f"{eco}:{pkg_clean.lower()}"
    raw_data: dict[str, Any] | None = cache.get_json("deps_dev", cache_key)

    if raw_data is None:
        encoded_pkg = quote(pkg_clean, safe="")
        headers = {"User-Agent": USER_AGENT}
        pkg_resp = await get_with_retry(
            client,
            f"{_DEPS_DEV_API}/systems/{eco}/packages/{encoded_pkg}",
            headers=headers,
        )
        if pkg_resp.status_code == 404:
            return None
        pkg_resp.raise_for_status()
        pkg_json = pkg_resp.json()
        versions = [v for v in (pkg_json.get("versions") or []) if isinstance(v, dict)]
        if not versions:
            return None

        default_ver = next((v for v in versions if v.get("isDefault")), versions[-1])
        ver_key = default_ver.get("versionKey")
        ver_str = str(ver_key.get("version", "")) if isinstance(ver_key, dict) else ""
        published_at = default_ver.get("publishedAt")

        license_spdx: str | None = None
        source_url = f"https://deps.dev/{eco}/{encoded_pkg}"
        if ver_str:
            encoded_ver = quote(ver_str, safe="")
            ver_resp = await get_with_retry(
                client,
                f"{_DEPS_DEV_API}/systems/{eco}/packages/{encoded_pkg}/versions/{encoded_ver}",
                headers=headers,
            )
            if ver_resp.status_code == 200:
                ver_json = ver_resp.json()
                licenses = ver_json.get("licenses") or []
                if licenses:
                    license_spdx = ", ".join(str(x) for x in licenses)
                for link in ver_json.get("links") or []:
                    if (
                        isinstance(link, dict)
                        and link.get("label") == "SOURCE_REPO"
                        and link.get("url")
                    ):
                        source_url = str(link["url"])
                        break

        raw_data = {
            "name": pkg_clean,
            "canonical_id": f"{eco}:{pkg_clean}",
            "url": source_url,
            "description": f"{eco} package (latest: {ver_str})",
            "license_spdx": license_spdx,
            "last_updated": published_at,
            "latest_release": ver_str or None,
            "primary_language": _SYSTEM_LANG[eco],
        }
        cache.set_json(
            "deps_dev", cache_key, raw_data, ttl_seconds=settings.audit_cache_ttl_seconds
        )

    audit = ToolCandidateAudit(
        name=str(raw_data["name"]),
        source="deps_dev",
        canonical_id=str(raw_data["canonical_id"]),
        url=str(raw_data["url"]),
        description=raw_data.get("description"),
        license_spdx=raw_data.get("license_spdx"),
        last_updated=raw_data.get("last_updated"),
        latest_release=raw_data.get("latest_release"),
        primary_language=raw_data.get("primary_language"),
        mentioned_in_videos=list(mentioned_in_videos or []),
        compatibility=CompatibilityCheck(status="unknown", score=50.0),
    )
    audit.compatibility = evaluate_compatibility(audit, profile)
    return audit
