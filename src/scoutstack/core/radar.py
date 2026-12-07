"""High-level framework-agnostic orchestration service for ScoutStack."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from scoutstack.core.blueprint import compose_blueprint
from scoutstack.core.cache import LocalCache
from scoutstack.core.config import Settings, load_settings
from scoutstack.core.gemini import GeminiAnalyzer
from scoutstack.core.models import (
    ArchitectureBlueprint,
    BatchTranscriptResult,
    BlueprintResult,
    McpDiscoveryReport,
    ProjectProfile,
    ToolAuditReport,
    ToolCandidateAudit,
    VisualInspectionResult,
    YouTubeRadarResult,
)
from scoutstack.core.project_profiler import inspect_project
from scoutstack.core.providers.deps_dev import audit_registry_package
from scoutstack.core.providers.github import (
    audit_github_repository,
    normalize_github_repo_id,
    search_github_repositories,
)
from scoutstack.core.providers.huggingface import (
    audit_hf_model,
    normalize_hf_id,
    search_hf_models,
)
from scoutstack.core.providers.mcp_registry import discover_mcp_servers_for_tools
from scoutstack.core.providers.youtube import (
    fetch_transcripts_batch,
    parse_video_id,
    search_youtube_radar,
)

_STATUS_ORDER = {
    "recommended": 0,
    "compatible_with_caveats": 1,
    "unknown": 2,
    "incompatible": 3,
}


def _candidate_sort_key(c: ToolCandidateAudit) -> tuple[int, float, int, int]:
    return (
        _STATUS_ORDER.get(c.compatibility.status, 9),
        -c.compatibility.score,
        -len(c.mentioned_in_videos),
        -(c.stars_or_likes or 0),
    )


def _select_balanced_candidates(
    candidates: list[ToolCandidateAudit],
    max_candidates: int,
) -> list[ToolCandidateAudit]:
    """Ensure multi-source queries preserve top results from each active source."""
    if len(candidates) <= max_candidates:
        return sorted(candidates, key=_candidate_sort_key)

    by_source: dict[str, list[ToolCandidateAudit]] = {}
    for item in candidates:
        by_source.setdefault(item.source, []).append(item)

    if len(by_source) <= 1:
        return sorted(candidates, key=_candidate_sort_key)[:max_candidates]

    for bucket in by_source.values():
        bucket.sort(key=_candidate_sort_key)

    reserved_per_source = max(1, min(3, max_candidates // (len(by_source) + 1)))
    selected: list[ToolCandidateAudit] = []
    seen_keys: set[tuple[str, str]] = set()

    for bucket in by_source.values():
        for item in bucket[:reserved_per_source]:
            key = (item.source, item.canonical_id.lower())
            if key not in seen_keys and len(selected) < max_candidates:
                selected.append(item)
                seen_keys.add(key)

    remaining = [
        item
        for item in sorted(candidates, key=_candidate_sort_key)
        if (item.source, item.canonical_id.lower()) not in seen_keys
    ]
    selected.extend(remaining[: max(0, max_candidates - len(selected))])
    selected.sort(key=_candidate_sort_key)
    return selected


class ScoutStackService:
    """Core service decoupled from MCP so it can run via STDIO, CLI, or FastAPI."""

    def __init__(
        self,
        settings: Settings | None = None,
        cache: LocalCache | None = None,
        gemini: GeminiAnalyzer | None = None,
    ) -> None:
        self.settings = settings or load_settings()
        self.cache = cache or LocalCache(self.settings.cache_db_path)
        self.gemini = gemini or GeminiAnalyzer(self.settings, self.cache)

    def profile_project(
        self,
        project_path: str | Path,
        *,
        probe_gpu: bool = True,
        probe_tools: list[str] | None = None,
        include_default_tools: bool = True,
    ) -> ProjectProfile:
        return inspect_project(
            project_path,
            probe_gpu=probe_gpu,
            probe_tools=probe_tools,
            include_default_tools=include_default_tools,
        )

    async def search_youtube(
        self,
        query: str,
        *,
        max_results: int = 12,
        window_days: int = 180,
        min_duration_seconds: int = 90,
        max_duration_seconds: int = 5400,
        sort_by: str = "signal_score",
    ) -> YouTubeRadarResult:
        return await search_youtube_radar(
            query,
            settings=self.settings,
            cache=self.cache,
            max_results=max_results,
            window_days=window_days,
            min_duration_seconds=min_duration_seconds,
            max_duration_seconds=max_duration_seconds,
            sort_by=sort_by,
        )

    async def get_transcripts(
        self,
        video_ids_or_urls: list[str],
        *,
        preferred_languages: list[str] | None = None,
        keyword_filter: str | None = None,
        max_snippets_per_video: int = 120,
        use_gemini_digest: bool = True,
        topic_context: str | None = None,
    ) -> BatchTranscriptResult:
        return await fetch_transcripts_batch(
            video_ids_or_urls,
            settings=self.settings,
            cache=self.cache,
            gemini=self.gemini,
            preferred_languages=preferred_languages,
            keyword_filter=keyword_filter,
            max_snippets_per_video=max_snippets_per_video,
            use_gemini_digest=use_gemini_digest,
            topic_context=topic_context,
        )

    async def discover_and_audit_tools(
        self,
        *,
        query: str | None = None,
        github_repos: list[str] | None = None,
        hf_models: list[str] | None = None,
        packages: list[str] | None = None,
        project_path: str | None = None,
        include_github_search: bool = True,
        include_hf_search: bool = False,
        video_mentions: dict[str, list[str]] | None = None,
        max_candidates: int = 15,
        probe_gpu: bool = True,
    ) -> ToolAuditReport:
        """Discover and audit GitHub repos, HF models, and registry packages against a project."""
        profile: ProjectProfile | None = None
        if project_path:
            profile = await asyncio.to_thread(
                self.profile_project,
                project_path,
                probe_gpu=probe_gpu,
                include_default_tools=False,
            )

        mentions_lookup = {k.lower(): v for k, v in (video_mentions or {}).items()}
        gh_targets: list[str] = []
        hf_targets: list[str] = []
        pkg_targets: list[tuple[str, str]] = []

        def _add_unique(bucket: list[str], value: str | None) -> None:
            if value and value.lower() not in {x.lower() for x in bucket}:
                bucket.append(value)

        warnings: list[str] = []
        seen_pkgs: set[tuple[str, str]] = set()

        for raw in github_repos or []:
            _add_unique(gh_targets, normalize_github_repo_id(raw))
        for raw in hf_models or []:
            _add_unique(hf_targets, normalize_hf_id(raw))
        for raw in packages or []:
            if ":" not in raw:
                warnings.append(
                    f"Ignoring malformed package spec {raw!r} (expected '<ecosystem>:<package>')."
                )
                continue
            eco_raw, pkg_raw = raw.split(":", 1)
            eco = eco_raw.strip().lower()
            pkg = pkg_raw.strip()
            if not eco or not pkg:
                warnings.append(
                    f"Ignoring malformed package spec {raw!r} (empty ecosystem or package name)."
                )
                continue
            pkg_key = (eco, pkg.lower())
            if pkg_key not in seen_pkgs:
                seen_pkgs.add(pkg_key)
                pkg_targets.append((eco, pkg))

        def _record_error(source_label: str, exc: BaseException) -> None:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {403, 429}:
                is_rate_limit = (
                    exc.response.status_code == 429
                    or exc.response.headers.get("x-ratelimit-remaining") == "0"
                )
                hint = (
                    " Set GITHUB_TOKEN to raise GitHub limit from 60 to 5,000 req/h."
                    if "github" in source_label.lower()
                    else " Set HF_TOKEN if hitting Hugging Face rate limits."
                    if "hugging" in source_label.lower()
                    else ""
                )
                reason = (
                    "rate limit reached" if is_rate_limit else "access denied or rate limit reached"
                )
                msg = f"{source_label} {reason} (HTTP {exc.response.status_code}).{hint}"
            else:
                msg = f"{source_label} failed: {exc}"
            if msg not in warnings:
                warnings.append(msg)

        timeout = httpx.Timeout(self.settings.http_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            # 1. Optional live discovery queries
            discovery_coros = []
            if query and include_github_search:
                discovery_coros.append(
                    (
                        "github",
                        search_github_repositories(
                            query, settings=self.settings, cache=self.cache, client=client, limit=8
                        ),
                    )
                )
            if query and include_hf_search:
                discovery_coros.append(
                    (
                        "hf",
                        search_hf_models(
                            query, settings=self.settings, cache=self.cache, client=client, limit=6
                        ),
                    )
                )

            if discovery_coros:
                raw_results = await asyncio.gather(
                    *(coro for _, coro in discovery_coros),
                    return_exceptions=True,
                )
                for (kind, _), res in zip(discovery_coros, raw_results, strict=True):
                    if isinstance(res, list):
                        for item in res:
                            if kind == "github":
                                _add_unique(gh_targets, item)
                            elif kind == "hf":
                                _add_unique(hf_targets, item)
                    elif isinstance(res, BaseException):
                        label = "GitHub search" if kind == "github" else "Hugging Face search"
                        _record_error(label, res)

            # 2. Parallel technical audits bounded by semaphore
            sem = asyncio.Semaphore(max(1, self.settings.max_concurrency))

            async def _run_gh(repo_id: str) -> ToolCandidateAudit | None:
                async with sem:
                    try:
                        return await audit_github_repository(
                            repo_id,
                            settings=self.settings,
                            cache=self.cache,
                            client=client,
                            profile=profile,
                            mentioned_in_videos=mentions_lookup.get(repo_id.lower(), []),
                        )
                    except Exception as exc:
                        _record_error(f"GitHub audit ({repo_id})", exc)
                        return None

            async def _run_hf(model_id: str) -> ToolCandidateAudit | None:
                async with sem:
                    try:
                        return await audit_hf_model(
                            model_id,
                            settings=self.settings,
                            cache=self.cache,
                            client=client,
                            profile=profile,
                            mentioned_in_videos=mentions_lookup.get(model_id.lower(), []),
                        )
                    except Exception as exc:
                        _record_error(f"Hugging Face audit ({model_id})", exc)
                        return None

            async def _run_pkg(eco: str, pkg: str) -> ToolCandidateAudit | None:
                async with sem:
                    try:
                        return await audit_registry_package(
                            eco,
                            pkg,
                            settings=self.settings,
                            cache=self.cache,
                            client=client,
                            profile=profile,
                            mentioned_in_videos=mentions_lookup.get(f"{eco}:{pkg}".lower(), []),
                        )
                    except Exception as exc:
                        _record_error(f"deps.dev audit ({eco}:{pkg})", exc)
                        return None

            active_buckets = sum(1 for b in (gh_targets, hf_targets, pkg_targets) if b)
            per_source_cap = (
                max(3, (max_candidates + active_buckets - 1) // active_buckets + 2)
                if active_buckets > 1
                else max_candidates
            )

            audit_tasks = [
                *(_run_gh(r) for r in gh_targets[:per_source_cap]),
                *(_run_hf(m) for m in hf_targets[:per_source_cap]),
                *(_run_pkg(eco, pkg) for eco, pkg in pkg_targets[:per_source_cap]),
            ]
            audited_raw = await asyncio.gather(*audit_tasks)

        candidates = _select_balanced_candidates(
            [item for item in audited_raw if item is not None],
            max_candidates=max_candidates,
        )

        return ToolAuditReport(
            query=query,
            project_profile_used=profile is not None,
            audited_count=len(candidates),
            candidates=candidates,
            warnings=warnings[:10],
        )

    async def inspect_video_segment(
        self,
        video_id_or_url: str,
        *,
        start_seconds: int,
        end_seconds: int,
        question: str,
        fps: float = 1.0,
    ) -> VisualInspectionResult:
        video_id = parse_video_id(video_id_or_url)
        return await self.gemini.inspect_video_segment(
            video_id=video_id,
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            question=question,
            fps=fps,
        )

    async def discover_mcp_integrations(
        self,
        tools: list[str],
        *,
        limit_per_tool: int = 5,
    ) -> McpDiscoveryReport:
        return await discover_mcp_servers_for_tools(
            tools,
            settings=self.settings,
            cache=self.cache,
            limit_per_tool=limit_per_tool,
        )

    def compose_architecture_blueprint(
        self,
        blueprint: ArchitectureBlueprint,
        *,
        save_to_path: str | None = None,
        workspace_root: str | None = None,
        overwrite: bool = False,
    ) -> BlueprintResult:
        return compose_blueprint(
            blueprint,
            save_to_path=save_to_path,
            workspace_root=workspace_root,
            overwrite=overwrite,
        )

    def search_cached_transcripts(self, query: str, limit: int = 10) -> list[dict[str, str]]:
        return self.cache.search_cached_transcripts(query, limit=limit)

    def status_summary(self) -> dict[str, object]:
        return {
            "cache_db_path": str(self.settings.cache_db_path),
            "cache_stats": self.cache.stats(),
            "optional_upgrades": {
                "gemini_enabled": self.settings.has_gemini,
                "gemini_model": self.settings.gemini_model if self.settings.has_gemini else None,
                "github_token_configured": self.settings.has_github_token,
                "hf_token_configured": self.settings.has_hf_token,
            },
        }
