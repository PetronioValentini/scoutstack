"""GitHub repository discovery and technical compatibility auditor."""

from __future__ import annotations

import asyncio
import json
import re
import tomllib
from datetime import UTC, datetime, timedelta
from typing import Any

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

_GITHUB_API = "https://api.github.com"
_RAW_GITHUB = "https://raw.githubusercontent.com"
_MAX_RAW_BYTES = 65_536
_README_VRAM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*gb\s*(?:of\s+)?(?:vram|gpu\s*memory|gpu)", re.I)
_README_CUDA_ONLY_RE = re.compile(
    r"\b(cuda[- ]only|requires\s+cuda|nvidia\s+gpu\s+required)\b", re.I
)


def github_headers(settings: Settings) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


def normalize_github_repo_id(raw: str) -> str | None:
    """Normalize a GitHub URL or owner/repo string into canonical 'owner/repo'."""
    cleaned = raw.strip().rstrip("/")
    match = re.search(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", cleaned, re.I)
    if match:
        owner = match.group(1)
        repo = match.group(2).removesuffix(".git")
    elif re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", cleaned):
        owner, raw_repo = cleaned.split("/", 1)
        repo = raw_repo.removesuffix(".git")
    else:
        return None

    if owner in {"", ".", ".."} or repo in {"", ".", ".."}:
        return None
    return f"{owner}/{repo}"


async def search_github_repositories(
    query: str,
    *,
    settings: Settings,
    cache: LocalCache,
    client: httpx.AsyncClient,
    limit: int = 8,
    min_stars: int = 20,
    pushed_within_days: int | None = 365,
) -> list[str]:
    """Search GitHub for active open-source repositories matching a topic query."""
    clamped = max(1, min(20, limit))
    cache_key = f"{query.strip().lower()}|n={clamped}|stars={min_stars}|days={pushed_within_days}"
    cached = cache.get_json("gh_search", cache_key)
    if isinstance(cached, list):
        return [str(item) for item in cached]

    qualifiers = [query.strip(), "archived:false"]
    if min_stars > 0:
        qualifiers.append(f"stars:>={min_stars}")
    if pushed_within_days is not None and pushed_within_days > 0:
        since = (datetime.now(UTC) - timedelta(days=pushed_within_days)).strftime("%Y-%m-%d")
        qualifiers.append(f"pushed:>={since}")

    resp = await get_with_retry(
        client,
        f"{_GITHUB_API}/search/repositories",
        params={"q": " ".join(qualifiers), "sort": "stars", "order": "desc", "per_page": clamped},
        headers=github_headers(settings),
    )
    resp.raise_for_status()
    payload = resp.json()
    repos = [
        str(item["full_name"])
        for item in payload.get("items", [])
        if isinstance(item, dict) and item.get("full_name")
    ]
    if repos:
        cache.set_json("gh_search", cache_key, repos, ttl_seconds=settings.search_cache_ttl_seconds)
    return repos


async def _safe_raw_text(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_bytes: int = _MAX_RAW_BYTES,
) -> str | None:
    """Best-effort size-bounded GET against raw.githubusercontent.com."""
    try:
        async with client.stream("GET", url, headers={"User-Agent": USER_AGENT}) as resp:
            if resp.status_code != 200:
                return None
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                remaining = max_bytes - total
                if remaining <= 0:
                    break
                chunks.append(chunk[:remaining])
                total += len(chunks[-1])
            return b"".join(chunks).decode("utf-8", errors="replace")
    except httpx.HTTPError:
        return None


async def _safe_latest_release(
    client: httpx.AsyncClient,
    canonical: str,
    headers: dict[str, str],
) -> str | None:
    """Best-effort fetch of latest GitHub release tag (never aborts repo audit)."""
    try:
        rel_resp = await get_with_retry(
            client,
            f"{_GITHUB_API}/repos/{canonical}/releases/latest",
            headers=headers,
        )
        if rel_resp.status_code == 200:
            rel_json = rel_resp.json()
            if isinstance(rel_json, dict):
                tag = rel_json.get("tag_name") or rel_json.get("name")
                return str(tag) if tag else None
    except (httpx.HTTPError, ValueError):
        return None
    return None


async def _probe_remote_manifests(
    owner_repo: str,
    default_branch: str,
    primary_language: str | None,
    client: httpx.AsyncClient,
) -> tuple[list[str], list[str], float | None]:
    """Best-effort fetch of language-relevant manifests and GPU README hints from raw.githubusercontent.com."""
    runtime_reqs: list[str] = []
    hardware_notes: list[str] = []
    estimated_vram_gb: float | None = None
    lang = (primary_language or "").lower()

    has_gpu_stack = False
    gpu_tokens = ("torch", "triton", "xformers", "flash-attn", "cupy", "bitsandbytes", "diffusers")

    if lang in {"", "python", "jupyter notebook"}:
        py_text = await _safe_raw_text(
            client, f"{_RAW_GITHUB}/{owner_repo}/{default_branch}/pyproject.toml"
        )
        if py_text is not None:
            try:
                data = tomllib.loads(py_text)
                project_tbl = data.get("project", {})
                if isinstance(project_tbl, dict):
                    if req_py := project_tbl.get("requires-python"):
                        runtime_reqs.append(f"python:{req_py}")
                    deps_blob = " ".join(
                        str(d).lower() for d in project_tbl.get("dependencies", []) or []
                    )
                    if any(tok in deps_blob for tok in gpu_tokens):
                        has_gpu_stack = True
                        hardware_notes.append(
                            "Uses GPU/PyTorch stack (check CUDA/VRAM requirements)."
                        )
            except tomllib.TOMLDecodeError:
                pass
        else:
            req_text = await _safe_raw_text(
                client,
                f"{_RAW_GITHUB}/{owner_repo}/{default_branch}/requirements.txt",
                max_bytes=16_384,
            )
            if req_text is not None:
                req_blob = req_text.lower()
                if any(tok in req_blob for tok in gpu_tokens):
                    has_gpu_stack = True
                    hardware_notes.append(
                        "Uses GPU/PyTorch stack (requirements.txt; check CUDA/VRAM requirements)."
                    )

    if lang in {"", "javascript", "typescript"}:
        pkg_text = await _safe_raw_text(
            client, f"{_RAW_GITHUB}/{owner_repo}/{default_branch}/package.json"
        )
        if pkg_text is not None:
            try:
                data = json.loads(pkg_text)
                if isinstance(data, dict):
                    engines = data.get("engines", {})
                    if isinstance(engines, dict) and engines.get("node"):
                        runtime_reqs.append(f"node:{engines['node']}")
            except json.JSONDecodeError:
                pass

    if lang == "rust":
        cargo_text = await _safe_raw_text(
            client, f"{_RAW_GITHUB}/{owner_repo}/{default_branch}/Cargo.toml"
        )
        if cargo_text is not None:
            try:
                data = tomllib.loads(cargo_text)
                pkg = data.get("package", {})
                if isinstance(pkg, dict) and pkg.get("rust-version"):
                    runtime_reqs.append(f"rust:>={pkg['rust-version']}")
            except tomllib.TOMLDecodeError:
                pass

    # If GPU stack is detected, read a lightweight README slice to extract explicit VRAM / CUDA notes
    if has_gpu_stack:
        readme_head = await _safe_raw_text(
            client,
            f"{_RAW_GITHUB}/{owner_repo}/{default_branch}/README.md",
            max_bytes=8192,
        )
        if readme_head is not None:
            vram_vals = sorted({float(m.group(1)) for m in _README_VRAM_RE.finditer(readme_head)})
            if vram_vals:
                estimated_vram_gb = vram_vals[0]
                hardware_notes.append(f"README mentions ~{vram_vals[0]:g} GB VRAM requirement.")
            if _README_CUDA_ONLY_RE.search(readme_head):
                hardware_notes.append("README indicates CUDA-only / NVIDIA GPU required.")

    return runtime_reqs, hardware_notes, estimated_vram_gb


async def audit_github_repository(
    owner_repo: str,
    *,
    settings: Settings,
    cache: LocalCache,
    client: httpx.AsyncClient,
    profile: ProjectProfile | None = None,
    mentioned_in_videos: list[str] | None = None,
) -> ToolCandidateAudit | None:
    """Audit a single GitHub repository for maintenance health, license, and compatibility."""
    canonical = normalize_github_repo_id(owner_repo)
    if not canonical:
        return None

    raw_data: dict[str, Any] | None = cache.get_json("gh_repo", canonical.lower())
    if raw_data is None:
        headers = github_headers(settings)
        repo_resp = await get_with_retry(
            client, f"{_GITHUB_API}/repos/{canonical}", headers=headers
        )
        if repo_resp.status_code == 404:
            return None
        repo_resp.raise_for_status()
        repo_json = repo_resp.json()

        default_branch = str(repo_json.get("default_branch") or "main")
        primary_language = repo_json.get("language")

        latest_release, (runtime_reqs, hardware_notes, estimated_vram_gb) = await asyncio.gather(
            _safe_latest_release(client, canonical, headers),
            _probe_remote_manifests(canonical, default_branch, primary_language, client),
        )

        lic_obj = repo_json.get("license") or {}
        license_spdx = lic_obj.get("spdx_id") if isinstance(lic_obj, dict) else None
        if license_spdx == "NOASSERTION":
            license_spdx = None

        raw_data = {
            "name": repo_json.get("name") or canonical.split("/")[-1],
            "canonical_id": repo_json.get("full_name") or canonical,
            "url": repo_json.get("html_url") or f"https://github.com/{canonical}",
            "description": repo_json.get("description"),
            "license_spdx": license_spdx,
            "stars_or_likes": repo_json.get("stargazers_count"),
            "open_issues": repo_json.get("open_issues_count"),
            "archived": bool(repo_json.get("archived", False)),
            "last_updated": repo_json.get("pushed_at") or repo_json.get("updated_at"),
            "latest_release": latest_release,
            "primary_language": repo_json.get("language"),
            "topics": list(repo_json.get("topics") or [])[:12],
            "runtime_requirements": runtime_reqs,
            "hardware_notes": hardware_notes,
            "estimated_vram_gb": estimated_vram_gb,
        }
        cache.set_json(
            "gh_repo", canonical.lower(), raw_data, ttl_seconds=settings.audit_cache_ttl_seconds
        )

    audit = ToolCandidateAudit(
        name=str(raw_data["name"]),
        source="github",
        canonical_id=str(raw_data["canonical_id"]),
        url=str(raw_data["url"]),
        description=raw_data.get("description"),
        license_spdx=raw_data.get("license_spdx"),
        stars_or_likes=raw_data.get("stars_or_likes"),
        open_issues=raw_data.get("open_issues"),
        archived=bool(raw_data.get("archived", False)),
        last_updated=raw_data.get("last_updated"),
        latest_release=raw_data.get("latest_release"),
        primary_language=raw_data.get("primary_language"),
        topics=list(raw_data.get("topics") or []),
        runtime_requirements=list(raw_data.get("runtime_requirements") or []),
        hardware_notes=list(raw_data.get("hardware_notes") or []),
        estimated_vram_gb=raw_data.get("estimated_vram_gb"),
        mentioned_in_videos=list(mentioned_in_videos or []),
        compatibility=CompatibilityCheck(status="unknown", score=50.0),
    )
    audit.compatibility = evaluate_compatibility(audit, profile)
    return audit
