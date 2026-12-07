"""Typed Pydantic v2 domain models for ScoutStack."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class HardwareInfo(BaseModel):
    """Detected local hardware capabilities relevant for tool/model compatibility."""

    os_name: str
    arch: str
    ram_gb: float | None = None
    gpu_name: str | None = None
    vram_gb: float | None = None
    cuda_version: str | None = None
    is_apple_silicon: bool = False


class ProjectProfile(BaseModel):
    """Normalized profile of the user's current workspace/repository."""

    root_path: str
    languages: list[str] = Field(default_factory=list)
    runtime_versions: dict[str, str] = Field(default_factory=dict)
    package_managers: list[str] = Field(default_factory=list)
    frameworks_and_deps: list[str] = Field(default_factory=list)
    project_license: str | None = None
    hardware: HardwareInfo
    installed_tools: dict[str, str] = Field(default_factory=dict)
    missing_probed_tools: list[str] = Field(default_factory=list)
    detected_manifests: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


LinkKind = Literal["github", "huggingface", "arxiv", "pypi", "npm", "docs", "other"]


class ExtractedLink(BaseModel):
    """Technical link extracted from video descriptions or metadata."""

    url: str
    kind: LinkKind
    canonical_id: str
    mention_count: int = 1
    source_video_ids: list[str] = Field(default_factory=list)


class VideoCandidate(BaseModel):
    """YouTube video candidate scored for technical signal vs. clickbait."""

    video_id: str
    title: str
    url: str
    channel: str
    upload_date: str | None = None
    duration_seconds: int | None = None
    view_count: int | None = None
    like_count: int | None = None
    description_excerpt: str = ""
    extracted_links: list[ExtractedLink] = Field(default_factory=list)
    signal_score: float = Field(ge=0.0, le=100.0)
    score_reasons: list[str] = Field(default_factory=list)


class YouTubeRadarResult(BaseModel):
    """Result of scanning YouTube for recent technical videos on a topic."""

    query: str
    window_days: int
    total_scanned: int
    filtered_out: int
    videos: list[VideoCandidate] = Field(default_factory=list)
    top_links: list[ExtractedLink] = Field(default_factory=list)
    cached: bool = False
    warnings: list[str] = Field(default_factory=list)


class TranscriptSnippet(BaseModel):
    """Single timestamped transcript snippet."""

    start: float
    duration: float = 0.0
    text: str
    timestamp_url: str


class VisualCue(BaseModel):
    """Timestamp range where important visual info appears on screen."""

    start_seconds: int
    end_seconds: int
    reason: str
    timestamp_url: str = ""


class ToolMention(BaseModel):
    """Structured tool/library/model mention extracted from a transcript."""

    name: str
    url: str | None = None
    category: str | None = None
    license_mentioned: str | None = None
    hardware_requirements: str | None = None
    is_paid_service: bool = False
    pricing_notes: str | None = None
    creator_sentiment: Literal["positive", "mixed", "negative", "neutral"] = "neutral"
    pros: list[str] = Field(default_factory=list)
    cons: list[str] = Field(default_factory=list)
    timestamp_seconds: int | None = None
    timestamp_url: str | None = None


class PreDigestedVideo(BaseModel):
    """Compact structured digest produced by optional Gemini text pre-digestion."""

    video_id: str
    summary: str
    clickbait_verdict: Literal["high_signal", "moderate", "clickbait"] = "moderate"
    tools_mentioned: list[ToolMention] = Field(default_factory=list)
    workflows_mentioned: list[str] = Field(default_factory=list)
    visual_cues: list[VisualCue] = Field(default_factory=list)


class VideoTranscriptResult(BaseModel):
    """Transcript retrieval and optional structured digest for one video."""

    video_id: str
    url: str
    language: str | None = None
    source: Literal["cache", "youtube-transcript-api", "yt-dlp", "error"]
    error: str | None = None
    digest_warning: str | None = None
    snippet_count: int = 0
    snippets: list[TranscriptSnippet] = Field(default_factory=list)
    digest: PreDigestedVideo | None = None


class BatchTranscriptResult(BaseModel):
    """Result of batch-fetching transcripts across multiple videos."""

    requested: int
    succeeded: int
    failed: int
    used_gemini_digest: bool = False
    results: list[VideoTranscriptResult] = Field(default_factory=list)


CompatibilityStatus = Literal[
    "recommended",
    "compatible_with_caveats",
    "incompatible",
    "unknown",
]

ExecutionTier = Literal["local_oss", "cloud_notebook_oss", "paid_api", "hybrid"]
HardwareFit = Literal["fits_local", "tight_local", "needs_cloud_or_api", "not_applicable"]


class CompatibilityCheck(BaseModel):
    """Project compatibility verdict for an audited open-source tool or model."""

    status: CompatibilityStatus
    score: float = Field(ge=0.0, le=100.0)
    hardware_fit: HardwareFit = "not_applicable"
    recommended_tier: ExecutionTier = "local_oss"
    cloud_or_api_fallback: str | None = None
    reasons: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)


class ToolCandidateAudit(BaseModel):
    """Objective technical audit of an open-source repo, model, or package."""

    name: str
    source: Literal["github", "huggingface", "deps_dev"]
    canonical_id: str
    url: str
    description: str | None = None
    license_spdx: str | None = None
    stars_or_likes: int | None = None
    downloads: int | None = None
    open_issues: int | None = None
    archived: bool = False
    last_updated: str | None = None
    latest_release: str | None = None
    primary_language: str | None = None
    topics: list[str] = Field(default_factory=list)
    runtime_requirements: list[str] = Field(default_factory=list)
    hardware_notes: list[str] = Field(default_factory=list)
    estimated_vram_gb: float | None = None
    quantized_vram_gb: float | None = None
    mentioned_in_videos: list[str] = Field(default_factory=list)
    compatibility: CompatibilityCheck


class ToolAuditReport(BaseModel):
    """Ranked audit report of open-source candidates against a project profile."""

    query: str | None = None
    project_profile_used: bool = False
    audited_count: int
    candidates: list[ToolCandidateAudit] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class VisualInspectionResult(BaseModel):
    """On-demand visual inspection of a specific YouTube video time window."""

    video_id: str
    start_seconds: int
    end_seconds: int
    fps: float
    timestamp_url: str
    model: str | None = None
    available: bool
    analysis: str | None = None
    error: str | None = None


class McpIntegrationCandidate(BaseModel):
    """Discovered MCP server that connects an AI agent to a chosen tool or service."""

    name: str
    query_tool: str
    source: Literal["official_registry", "github"]
    canonical_id: str
    description: str | None = None
    repo_url: str | None = None
    website_url: str | None = None
    version: str | None = None
    license_spdx: str | None = None
    stars: int | None = None
    last_updated: str | None = None
    archived: bool = False
    transport: Literal["stdio", "http", "sse", "unknown"] = "unknown"
    install_hint: str | None = None
    required_env_vars: list[str] = Field(default_factory=list)
    trust_signals: list[str] = Field(default_factory=list)


class McpDiscoveryReport(BaseModel):
    """Result of searching Official MCP Registry and GitHub for tool integrations."""

    requested_tools: list[str] = Field(default_factory=list)
    total_found: int = 0
    integrations_by_tool: dict[str, list[McpIntegrationCandidate]] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class StackLayerDecision(BaseModel):
    """One architectural decision layer inside a project blueprint."""

    layer: str
    choice: str
    rationale: str
    alternatives_considered: list[str] = Field(default_factory=list)
    license_spdx: str | None = None
    source_url: str | None = None


class WorkflowStage(BaseModel):
    """Single stage in an end-to-end technical or creative workflow pipeline."""

    order: int
    name: str
    input_artifact: str
    output_artifact: str
    primary_tool: str
    execution_tier: ExecutionTier = "local_oss"
    hardware_fit: HardwareFit = "not_applicable"
    fallback_option: str | None = None
    mcp_server: str | None = None
    notes: str | None = None


class WorkflowPipeline(BaseModel):
    """Multi-step workflow combining local tools, cloud notebooks, and/or APIs."""

    name: str
    description: str
    stages: list[WorkflowStage] = Field(default_factory=list)


class RecommendedMcpConfig(BaseModel):
    """Ready-to-review MCP server entry for the user's client configuration."""

    server_key: str
    purpose: str
    transport: Literal["stdio", "http", "sse"] = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    env_vars: dict[str, str] = Field(default_factory=dict)
    repo_url: str | None = None
    trust_note: str | None = None


class ArchitectureBlueprint(BaseModel):
    """Complete project architecture, workflow, and MCP integration blueprint."""

    project_name: str
    goal: str
    target_platforms: list[str] = Field(default_factory=list)
    hardware_summary: str | None = None
    stack_decisions: list[StackLayerDecision] = Field(default_factory=list)
    workflows: list[WorkflowPipeline] = Field(default_factory=list)
    recommended_mcps: list[RecommendedMcpConfig] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)


class BlueprintResult(BaseModel):
    """Rendered Markdown, MCP JSON config, and optional saved file path."""

    blueprint: ArchitectureBlueprint
    markdown: str
    mcp_servers_json: dict[str, object]
    saved_path: str | None = None


class DoctorProjectSummary(BaseModel):
    """Workspace summary included in `scoutstack doctor` diagnostics."""

    root_path: str
    languages: list[str] = Field(default_factory=list)
    runtime_versions: dict[str, str] = Field(default_factory=dict)
    project_license: str | None = None
    installed_tools: dict[str, str] = Field(default_factory=dict)


class DoctorCacheSummary(BaseModel):
    """Local SQLite cache summary for `scoutstack doctor`."""

    db_path: str
    stats: dict[str, int] = Field(default_factory=dict)


class DoctorUpgradesSummary(BaseModel):
    """Status of optional API key and SDK upgrades."""

    gemini_api_key_set: bool = False
    gemini_sdk_installed: bool = False
    gemini_ready: bool = False
    github_token_set: bool = False
    hf_token_set: bool = False


class DoctorReport(BaseModel):
    """Typed diagnostic report returned by `scoutstack doctor`."""

    version: str
    bundled_skills: list[str] = Field(default_factory=list)
    skills_dir: str
    project: DoctorProjectSummary
    hardware: HardwareInfo
    cache: DoctorCacheSummary
    optional_upgrades: DoctorUpgradesSummary
