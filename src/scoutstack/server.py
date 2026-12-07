"""FastMCP 4 server exposing ScoutStack tools, background tasks, and Skills over MCP."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.skills.provider import SkillsDirectoryProvider
from fastmcp_tasks import TasksExtension
from pydantic import Field

from scoutstack import __version__
from scoutstack.core.config import Settings, load_settings
from scoutstack.core.models import (
    ArchitectureBlueprint,
    BatchTranscriptResult,
    BlueprintResult,
    McpDiscoveryReport,
    ProjectProfile,
    ToolAuditReport,
    VisualInspectionResult,
    YouTubeRadarResult,
)
from scoutstack.core.radar import ScoutStackService


def _resolve_skills_dir() -> Path:
    """Resolve bundled skills in both installed wheel and editable checkout layouts."""
    pkg_skills = Path(__file__).resolve().parent / "skills"
    if pkg_skills.is_dir():
        return pkg_skills
    repo_skills = Path(__file__).resolve().parents[2] / "skills"
    if repo_skills.is_dir():
        return repo_skills
    return pkg_skills


def create_server(settings: Settings | None = None) -> FastMCP:
    """Create and configure the ScoutStack FastMCP 4 server instance."""
    resolved_settings = settings or load_settings()
    service = ScoutStackService(settings=resolved_settings)

    mcp = FastMCP(
        name="ScoutStack",
        version=__version__,
        instructions=(
            "ScoutStack is a project-aware open-source tool discovery, compatibility radar, "
            "and interactive stack/workflow architect. Use 'scoutstack-radar' for focused "
            "single-capability discovery and 'scoutstack-architect' for progressive, "
            "option-based multi-layer stack, workflow, and MCP integration design. Always call "
            "inspect_project_profile first to ground hardware, RAM, VRAM, license, and "
            "installed local tools before recommending local OSS, cloud GPU/notebooks, or commercial APIs."
        ),
        providers=[SkillsDirectoryProvider(_resolve_skills_dir())],
    )

    # Enable MCP 2.0 protocol-native background tasks for batch video/repo processing
    mcp.add_extension(TasksExtension(url="memory://"))

    @mcp.resource("scoutstack://status")
    def get_server_status() -> dict[str, object]:
        """Return local SQLite cache stats and enabled optional upgrades (no secrets)."""
        return {"version": __version__, **service.status_summary()}

    @mcp.tool()
    async def inspect_project_profile(
        project_path: Annotated[
            str,
            Field(
                description="Path to the local project/workspace directory to inspect (e.g. '.' or absolute path)."
            ),
        ] = ".",
        probe_gpu: Annotated[
            bool,
            Field(
                description="Whether to probe local GPU/VRAM/CUDA info via nvidia-smi or Apple Silicon detection."
            ),
        ] = True,
        probe_tools: Annotated[
            list[str] | None,
            Field(
                max_length=20,
                description="Optional domain-specific CLI or application binary names to probe on PATH (max 20).",
            ),
        ] = None,
    ) -> ProjectProfile:
        """Inspect a local repository & machine: languages, runtimes, deps, license, RAM, GPU/VRAM, and installed CLIs."""
        return await asyncio.to_thread(
            service.profile_project,
            project_path,
            probe_gpu=probe_gpu,
            probe_tools=probe_tools,
        )

    @mcp.tool(task=True)
    async def search_youtube_radar(
        query: Annotated[
            str,
            Field(description="Technical topic or tool category to scout on YouTube."),
        ],
        max_results: Annotated[
            int,
            Field(ge=1, le=30, description="Number of filtered videos to return (1-30)."),
        ] = 12,
        window_days: Annotated[
            int,
            Field(ge=1, le=1095, description="Only keep videos uploaded within the last N days."),
        ] = 180,
        min_duration_seconds: Annotated[
            int,
            Field(
                ge=0,
                description="Minimum video duration in seconds (default 90s filters out Shorts).",
            ),
        ] = 90,
        max_duration_seconds: Annotated[
            int,
            Field(
                ge=60,
                description="Maximum video duration in seconds (default 5400s filters long livestreams).",
            ),
        ] = 5400,
        sort_by: Annotated[
            Literal["signal_score", "views", "recent"],
            Field(
                description="Ranking strategy: anti-clickbait 'signal_score' (default), 'views', or 'recent'."
            ),
        ] = "signal_score",
    ) -> YouTubeRadarResult:
        """Search YouTube with zero API keys, score anti-clickbait technical signal, and extract repo/model links."""
        return await service.search_youtube(
            query,
            max_results=max_results,
            window_days=window_days,
            min_duration_seconds=min_duration_seconds,
            max_duration_seconds=max_duration_seconds,
            sort_by=sort_by,
        )

    @mcp.tool(task=True)
    async def get_transcripts(
        video_ids_or_urls: Annotated[
            list[str],
            Field(
                min_length=1,
                max_length=30,
                description="List of YouTube video IDs or URLs to transcribe in parallel.",
            ),
        ],
        preferred_languages: Annotated[
            list[str] | None,
            Field(
                description="Preferred subtitle language codes in priority order (default: ['en', 'pt', 'pt-BR', 'es'])."
            ),
        ] = None,
        keyword_filter: Annotated[
            str | None,
            Field(
                description="Optional space-separated keywords to keep only matching timestamp windows + context."
            ),
        ] = None,
        max_snippets_per_video: Annotated[
            int,
            Field(
                ge=5,
                le=400,
                description="Cap on returned snippets per video to protect context window.",
            ),
        ] = 120,
        use_gemini_digest: Annotated[
            bool,
            Field(
                description="If GEMINI_API_KEY is configured, pre-digest transcripts into compact structured JSON."
            ),
        ] = True,
        topic_context: Annotated[
            str | None,
            Field(
                description="Research goal context passed to the optional Gemini pre-digestion step."
            ),
        ] = None,
    ) -> BatchTranscriptResult:
        """Fetch YouTube transcripts in parallel with SQLite WAL+FTS5 caching and optional Gemini structured digest."""
        return await service.get_transcripts(
            video_ids_or_urls,
            preferred_languages=preferred_languages,
            keyword_filter=keyword_filter,
            max_snippets_per_video=max_snippets_per_video,
            use_gemini_digest=use_gemini_digest,
            topic_context=topic_context,
        )

    @mcp.tool(task=True)
    async def discover_and_audit_tools(
        query: Annotated[
            str | None,
            Field(
                description="Optional search query to discover GitHub repos and/or Hugging Face models directly."
            ),
        ] = None,
        github_repos: Annotated[
            list[str] | None,
            Field(
                description="Specific GitHub repos ('owner/repo' or URLs), e.g. extracted by search_youtube_radar."
            ),
        ] = None,
        hf_models: Annotated[
            list[str] | None,
            Field(description="Specific Hugging Face models/spaces ('org/name' or URLs) to audit."),
        ] = None,
        packages: Annotated[
            list[str] | None,
            Field(
                description="Specific registry packages formatted as '<ecosystem>:<package_name>' (ecosystems: pypi, npm, cargo, go)."
            ),
        ] = None,
        project_path: Annotated[
            str | None,
            Field(
                description="Optional local project directory to score compatibility against (stack, license, hardware)."
            ),
        ] = None,
        include_github_search: Annotated[
            bool,
            Field(description="When query is set, also search GitHub repositories directly."),
        ] = True,
        include_hf_search: Annotated[
            bool,
            Field(
                description="When query is set, also search Hugging Face Hub models (recommended for AI/ML/3D tasks)."
            ),
        ] = False,
        video_mentions: Annotated[
            dict[str, list[str]] | None,
            Field(
                description="Optional map of canonical_id -> list of YouTube video IDs that cited the tool."
            ),
        ] = None,
        max_candidates: Annotated[
            int,
            Field(ge=1, le=30, description="Maximum audited candidates to return."),
        ] = 15,
    ) -> ToolAuditReport:
        """Discover and audit GitHub repos, Hugging Face models, and PyPI/npm/Cargo/Go packages for project compatibility."""
        return await service.discover_and_audit_tools(
            query=query,
            github_repos=github_repos,
            hf_models=hf_models,
            packages=packages,
            project_path=project_path,
            include_github_search=include_github_search,
            include_hf_search=include_hf_search,
            video_mentions=video_mentions,
            max_candidates=max_candidates,
        )

    @mcp.tool()
    async def inspect_video_segment(
        video_id_or_url: Annotated[
            str,
            Field(
                description="YouTube video ID or URL containing an on-screen benchmark, diagram, code, or demo."
            ),
        ],
        start_seconds: Annotated[
            int,
            Field(ge=0, description="Start offset in seconds."),
        ],
        end_seconds: Annotated[
            int,
            Field(
                ge=1,
                description="End offset in seconds (automatically capped to a 180s window to save quota).",
            ),
        ],
        question: Annotated[
            str,
            Field(
                description="Specific question about what is shown visually (e.g. 'Extract the VRAM/FPS benchmark table')."
            ),
        ],
        fps: Annotated[
            float,
            Field(
                ge=0.25,
                le=2.0,
                description="Frame sampling rate sent to Gemini (0.25-2.0, default 1.0).",
            ),
        ] = 1.0,
    ) -> VisualInspectionResult:
        """Visually inspect a short YouTube segment on demand using Gemini (optional upgrade via GEMINI_API_KEY)."""
        return await service.inspect_video_segment(
            video_id_or_url,
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            question=question,
            fps=fps,
        )

    @mcp.tool()
    async def discover_mcp_integrations(
        tools: Annotated[
            list[str],
            Field(
                min_length=1,
                max_length=12,
                description="Tool, engine, cloud environment, or service names to find MCP servers for.",
            ),
        ],
        limit_per_tool: Annotated[
            int,
            Field(ge=1, le=15, description="Maximum MCP candidates to return per requested tool."),
        ] = 5,
    ) -> McpDiscoveryReport:
        """Discover verified MCP servers for chosen tools via the Official MCP Registry and GitHub (zero API keys)."""
        return await service.discover_mcp_integrations(tools, limit_per_tool=limit_per_tool)

    @mcp.tool()
    def compose_architecture_blueprint(
        blueprint: Annotated[
            ArchitectureBlueprint,
            Field(
                description="Structured stack decisions, multi-step workflows, and recommended opt-in MCP configs."
            ),
        ],
    ) -> BlueprintResult:
        """Render a clean Markdown architecture + Mermaid workflow blueprint and ready-to-paste mcpServers JSON (read-only)."""
        return service.compose_architecture_blueprint(blueprint)

    @mcp.tool()
    def search_cached_transcripts(
        query: Annotated[
            str,
            Field(
                description="Full-text search query over locally cached YouTube transcripts (SQLite FTS5)."
            ),
        ],
        limit: Annotated[
            int,
            Field(ge=1, le=30, description="Maximum matching excerpts to return."),
        ] = 10,
    ) -> list[dict[str, str]]:
        """Instantly search previously cached video transcripts locally using SQLite FTS5."""
        return service.search_cached_transcripts(query, limit=limit)

    return mcp
