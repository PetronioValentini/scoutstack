"""Zero-API-key MCP server discovery via Official MCP Registry + GitHub."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

import httpx

from scoutstack.core.cache import LocalCache
from scoutstack.core.config import USER_AGENT, Settings
from scoutstack.core.http import get_with_retry
from scoutstack.core.models import McpDiscoveryReport, McpIntegrationCandidate
from scoutstack.core.providers.github import github_headers, normalize_github_repo_id

_MCP_REGISTRY_URL = "https://registry.modelcontextprotocol.io/v0/servers"
_GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"


def _parse_registry_entry(
    raw_entry: dict[str, Any],
    query_tool: str,
) -> McpIntegrationCandidate | None:
    """Parse an Official MCP Registry v0/v0.1 server entry defensively."""
    server_obj = raw_entry.get("server") if isinstance(raw_entry.get("server"), dict) else raw_entry
    if not isinstance(server_obj, dict):
        return None

    name = str(server_obj.get("name") or "").strip()
    if not name:
        return None

    description = server_obj.get("description")
    version = server_obj.get("version")
    website_url = server_obj.get("websiteUrl") or server_obj.get("website_url")

    repo_obj = server_obj.get("repository")
    repo_url: str | None = None
    if isinstance(repo_obj, dict) and repo_obj.get("url"):
        repo_url = str(repo_obj["url"]).strip()
    elif isinstance(repo_obj, str):
        repo_url = repo_obj.strip()

    transport: Literal["stdio", "http", "sse", "unknown"] = "unknown"
    install_hint: str | None = None
    required_envs: list[str] = []

    packages = server_obj.get("packages") or []
    if isinstance(packages, list):
        for pkg in packages:
            if not isinstance(pkg, dict):
                continue
            reg_type = str(pkg.get("registryType") or pkg.get("registry_type") or "").lower()
            identifier = str(pkg.get("identifier") or pkg.get("name") or "").strip()
            pkg_transport = pkg.get("transport")
            if isinstance(pkg_transport, dict):
                t_type = str(pkg_transport.get("type") or "").lower()
                if t_type == "stdio":
                    transport = "stdio"
                elif t_type in {"http", "streamable-http"}:
                    transport = "http"
                elif t_type == "sse":
                    transport = "sse"

            if identifier and not install_hint:
                if reg_type == "pypi":
                    install_hint = f"uvx {identifier}"
                    if transport == "unknown":
                        transport = "stdio"
                elif reg_type == "npm":
                    install_hint = f"npx -y {identifier}"
                    if transport == "unknown":
                        transport = "stdio"
                elif reg_type in {"oci", "docker"}:
                    install_hint = f"docker run --rm -i {identifier}"
                    if transport == "unknown":
                        transport = "stdio"

            env_list = pkg.get("environmentVariables") or pkg.get("environment_variables") or []
            if isinstance(env_list, list):
                for env in env_list:
                    if isinstance(env, dict) and env.get("name"):
                        env_name = str(env["name"]).strip()
                        if env_name and env_name not in required_envs:
                            required_envs.append(env_name)

    remotes = server_obj.get("remotes") or []
    if isinstance(remotes, list) and not install_hint:
        for rem in remotes:
            if not isinstance(rem, dict):
                continue
            rem_url = str(rem.get("url") or "").strip()
            rem_type = str(rem.get("type") or rem.get("transportType") or "").lower()
            if rem_url:
                install_hint = rem_url
                transport = "sse" if rem_type == "sse" else "http"
                break

    trust_signals = ["Listed in Official MCP Registry"]
    if repo_url:
        trust_signals.append("Public source repository linked")
    if required_envs:
        trust_signals.append(f"Requires env config: {', '.join(required_envs[:4])}")

    canonical = normalize_github_repo_id(repo_url) if repo_url else None

    return McpIntegrationCandidate(
        name=name,
        query_tool=query_tool,
        source="official_registry",
        canonical_id=canonical or name,
        description=str(description).strip() if description else None,
        repo_url=repo_url,
        website_url=str(website_url).strip() if website_url else None,
        version=str(version).strip() if version else None,
        transport=transport,
        install_hint=install_hint,
        required_env_vars=required_envs,
        trust_signals=trust_signals,
    )


def _matches_tool_boundary(tool_query: str, text: str) -> bool:
    """Require word/delimiter boundary match to prevent substring noise (e.g. colab != wiscolabs)."""
    escaped = re.escape(tool_query.strip().lower())
    pattern = rf"(?:^|[^a-z0-9]){escaped}(?:$|[^a-z0-9])"
    return bool(re.search(pattern, text.lower()))


async def _search_official_registry(
    tool_query: str,
    *,
    client: httpx.AsyncClient,
    limit: int,
    warnings: list[str],
) -> list[McpIntegrationCandidate]:
    cleaned = tool_query.strip()
    if len(cleaned) < 2:
        return []
    try:
        resp = await get_with_retry(
            client,
            _MCP_REGISTRY_URL,
            params={"search": cleaned, "limit": max(5, min(25, limit * 3))},
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        )
        if resp.status_code != 200:
            warnings.append(
                f"Official MCP Registry returned HTTP {resp.status_code} for '{cleaned}'."
            )
            return []
        payload = resp.json()
        raw_servers = payload.get("servers") if isinstance(payload, dict) else []
        if not isinstance(raw_servers, list):
            return []
        parsed: list[McpIntegrationCandidate] = []
        for entry in raw_servers:
            if not isinstance(entry, dict):
                continue
            cand = _parse_registry_entry(entry, cleaned)
            if cand is None:
                continue
            haystack = f"{cand.name} {cand.canonical_id} {cand.description or ''}"
            if _matches_tool_boundary(cleaned, haystack):
                parsed.append(cand)
        return parsed[:limit]
    except Exception as exc:
        warnings.append(f"Official MCP Registry lookup failed for '{cleaned}': {exc}")
        return []


async def _search_github_mcp_servers(
    tool_query: str,
    *,
    settings: Settings,
    client: httpx.AsyncClient,
    limit: int,
    warnings: list[str],
) -> list[McpIntegrationCandidate]:
    cleaned = tool_query.strip()
    if not cleaned:
        return []
    try:
        resp = await get_with_retry(
            client,
            _GITHUB_SEARCH_URL,
            params={
                "q": f"{cleaned} mcp server in:name,description,topics archived:false",
                "sort": "stars",
                "order": "desc",
                "per_page": max(1, min(15, limit)),
            },
            headers=github_headers(settings),
        )
        if resp.status_code in {403, 429}:
            warnings.append(
                "GitHub API rate limit reached (HTTP "
                f"{resp.status_code}) while searching MCP servers — set GITHUB_TOKEN to raise limit to 5,000 req/h."
            )
            return []
        if resp.status_code != 200:
            warnings.append(f"GitHub MCP search returned HTTP {resp.status_code} for '{cleaned}'.")
            return []
        items = resp.json().get("items") or []
    except Exception as exc:
        warnings.append(f"GitHub MCP search failed for '{cleaned}': {exc}")
        return []

    candidates: list[McpIntegrationCandidate] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("full_name"):
            continue
        full_name = str(item["full_name"])
        repo_url = str(item.get("html_url") or f"https://github.com/{full_name}")
        stars = item.get("stargazers_count")
        lang = str(item.get("language") or "").lower()
        lic_obj = item.get("license") or {}
        lic_spdx = lic_obj.get("spdx_id") if isinstance(lic_obj, dict) else None
        if lic_spdx == "NOASSERTION":
            lic_spdx = lic_obj.get("name") if isinstance(lic_obj, dict) else None

        install_hint: str | None = None
        if lang == "python":
            install_hint = f"Check README for uvx / Python package entrypoint ({repo_url})"
        elif lang in {"typescript", "javascript"}:
            install_hint = f"Check README for npx / npm package ({repo_url})"

        trust: list[str] = []
        if isinstance(stars, int) and stars >= 500:
            trust.append(f"High community adoption ({stars:,} GitHub stars)")
        elif isinstance(stars, int) and stars >= 50:
            trust.append(f"Active GitHub community ({stars:,} stars)")
        if lic_spdx:
            trust.append(f"License: {lic_spdx}")

        candidates.append(
            McpIntegrationCandidate(
                name=str(item.get("name") or full_name),
                query_tool=cleaned,
                source="github",
                canonical_id=full_name,
                description=str(item.get("description") or "").strip() or None,
                repo_url=repo_url,
                license_spdx=lic_spdx,
                stars=int(stars) if isinstance(stars, int) else None,
                last_updated=item.get("pushed_at") or item.get("updated_at"),
                archived=bool(item.get("archived", False)),
                transport="stdio" if lang in {"python", "typescript", "javascript"} else "unknown",
                install_hint=install_hint,
                trust_signals=trust,
            )
        )
    return candidates[:limit]


def _merge_mcp_candidates(
    registry_hits: list[McpIntegrationCandidate],
    github_hits: list[McpIntegrationCandidate],
    limit: int,
) -> list[McpIntegrationCandidate]:
    """Deduplicate registry and GitHub hits, enriching registry entries with GitHub metrics."""
    merged: dict[str, McpIntegrationCandidate] = {}

    for cand in registry_hits:
        key = cand.canonical_id.lower()
        merged[key] = cand

    for gh in github_hits:
        key = gh.canonical_id.lower()
        if key in merged:
            existing = merged[key]
            existing.stars = gh.stars
            existing.license_spdx = existing.license_spdx or gh.license_spdx
            existing.last_updated = existing.last_updated or gh.last_updated
            existing.archived = gh.archived
            for sig in gh.trust_signals:
                if sig not in existing.trust_signals:
                    existing.trust_signals.append(sig)
        else:
            merged[key] = gh

    def _rank_score(c: McpIntegrationCandidate) -> tuple[int, int, int, str]:
        registry_bonus = 300 if c.source == "official_registry" else 0
        effective_adoption = (c.stars or 0) + registry_bonus
        return (
            1 if c.archived else 0,
            -effective_adoption,
            0 if c.source == "official_registry" else 1,
            c.name.lower(),
        )

    ranked = sorted(merged.values(), key=_rank_score)
    return ranked[:limit]


async def discover_mcp_servers_for_tools(
    tools: list[str],
    *,
    settings: Settings,
    cache: LocalCache,
    limit_per_tool: int = 5,
) -> McpDiscoveryReport:
    """Discover MCP servers for a list of tool/service names using Official Registry + GitHub."""
    cleaned_tools = list(dict.fromkeys(t.strip() for t in tools if t and t.strip()))
    clamped_limit = max(1, min(15, limit_per_tool))

    integrations_by_tool: dict[str, list[McpIntegrationCandidate]] = {}
    warnings: list[str] = []
    timeout = httpx.Timeout(settings.http_timeout_seconds)

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        sem = asyncio.Semaphore(max(1, settings.max_concurrency))

        async def _discover_one(tool_name: str) -> tuple[str, list[McpIntegrationCandidate]]:
            cache_key = f"{tool_name.lower()}|n={clamped_limit}"
            cached = cache.get_json("mcp_discovery", cache_key)
            if isinstance(cached, list):
                return (
                    tool_name,
                    [McpIntegrationCandidate.model_validate(item) for item in cached],
                )

            tool_warnings: list[str] = []
            async with sem:
                reg_hits, gh_hits = await asyncio.gather(
                    _search_official_registry(
                        tool_name, client=client, limit=clamped_limit, warnings=tool_warnings
                    ),
                    _search_github_mcp_servers(
                        tool_name,
                        settings=settings,
                        client=client,
                        limit=clamped_limit,
                        warnings=tool_warnings,
                    ),
                )
            warnings.extend(tool_warnings)
            combined = _merge_mcp_candidates(reg_hits, gh_hits, limit=clamped_limit)
            # Only cache complete, warning-free lookups so transient 403/5xx never poison cache
            if combined and not tool_warnings:
                cache.set_json(
                    "mcp_discovery",
                    cache_key,
                    [item.model_dump(mode="json") for item in combined],
                    ttl_seconds=settings.audit_cache_ttl_seconds,
                )
            return tool_name, combined

        results = await asyncio.gather(*(_discover_one(t) for t in cleaned_tools))

    total = 0
    for tool_name, cands in results:
        integrations_by_tool[tool_name] = cands
        total += len(cands)

    return McpDiscoveryReport(
        requested_tools=cleaned_tools,
        total_found=total,
        integrations_by_tool=integrations_by_tool,
        warnings=list(dict.fromkeys(warnings)),
    )
