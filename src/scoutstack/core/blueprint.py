"""Generic architecture, workflow pipeline, and MCP configuration blueprint renderer."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

from scoutstack.core.models import (
    ArchitectureBlueprint,
    BlueprintResult,
    RecommendedMcpConfig,
)


def _sanitize_mermaid_label(text: str) -> str:
    return re.sub(r'["`\n\r]+', " ", text).strip()


def _escape_md_cell(text: str) -> str:
    return re.sub(r"[\r\n]+", " ", text).replace("|", "\\|").strip()


def _safe_md_url(url: str | None) -> str | None:
    """Validate http(s) scheme and escape Markdown link delimiters."""
    if not url:
        return None
    cleaned = re.sub(r"[\r\n\t ]+", "", url.strip())
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return cleaned.replace("(", "%28").replace(")", "%29").replace("|", "%7C")


def build_mcp_servers_json(recommended_mcps: list[RecommendedMcpConfig]) -> dict[str, object]:
    """Build a standard `mcpServers` JSON snippet compatible with major MCP clients."""
    servers: dict[str, object] = {}
    for cfg in recommended_mcps:
        entry: dict[str, object] = {}
        if cfg.transport == "stdio":
            if cfg.command:
                entry["command"] = cfg.command
            if cfg.args:
                entry["args"] = cfg.args
        else:
            if cfg.url:
                entry["url"] = cfg.url
            entry["transport"] = cfg.transport

        if cfg.env_vars:
            entry["env"] = cfg.env_vars
        servers[cfg.server_key] = entry
    return {"mcpServers": servers}


def render_blueprint_markdown(
    blueprint: ArchitectureBlueprint,
    mcp_json: dict[str, object],
) -> str:
    """Render an ArchitectureBlueprint into clean, shareable GitHub-Flavored Markdown."""
    lines: list[str] = [
        f"# {_escape_md_cell(blueprint.project_name)} — Stack & Workflow Blueprint",
        "",
        f"**Goal:** {blueprint.goal}",
    ]

    if blueprint.target_platforms:
        lines.append(f"**Target Platforms:** {', '.join(blueprint.target_platforms)}")
    if blueprint.hardware_summary:
        lines.append(f"**Detected Environment:** {blueprint.hardware_summary}")

    if blueprint.stack_decisions:
        lines.extend(
            [
                "",
                "## Stack Decisions",
                "",
                "| Layer | Choice | License | Rationale | Alternatives Considered |",
                "| :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for dec in blueprint.stack_decisions:
            safe_choice = _escape_md_cell(dec.choice)
            safe_url = _safe_md_url(dec.source_url)
            choice_cell = f"[{safe_choice}]({safe_url})" if safe_url else safe_choice
            lic = _escape_md_cell(dec.license_spdx) if dec.license_spdx else "—"
            alts = (
                _escape_md_cell(", ".join(dec.alternatives_considered))
                if dec.alternatives_considered
                else "—"
            )
            lines.append(
                f"| {_escape_md_cell(dec.layer)} | {choice_cell} | {lic} | "
                f"{_escape_md_cell(dec.rationale)} | {alts} |"
            )

    if blueprint.workflows:
        lines.extend(["", "## Proposed Workflows & Pipelines"])
        for wf in blueprint.workflows:
            lines.extend(["", f"### {wf.name}", "", wf.description, ""])
            ordered = sorted(wf.stages, key=lambda s: s.order)
            if ordered:
                lines.append("```mermaid")
                lines.append("flowchart LR")
                for idx, st in enumerate(ordered):
                    node_id = f"S{idx + 1}"
                    label = _sanitize_mermaid_label(f"{st.order}. {st.name} ({st.primary_tool})")
                    lines.append(f'    {node_id}["{label}"]')
                    if idx > 0:
                        prev_id = f"S{idx}"
                        edge_label = _sanitize_mermaid_label(st.input_artifact)
                        if edge_label:
                            lines.append(f'    {prev_id} -->|"{edge_label}"| {node_id}')
                        else:
                            lines.append(f"    {prev_id} --> {node_id}")
                lines.append("```")
                lines.extend(
                    [
                        "",
                        "| # | Stage | Input -> Output | Primary Tool | Execution Tier | Hardware Fit | Fallback | MCP Server |",
                        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
                    ]
                )
                for st in ordered:
                    io = _escape_md_cell(f"{st.input_artifact} -> {st.output_artifact}")
                    fb = _escape_md_cell(st.fallback_option) if st.fallback_option else "—"
                    mcp_srv = _escape_md_cell(st.mcp_server) if st.mcp_server else "—"
                    lines.append(
                        f"| {st.order} | {_escape_md_cell(st.name)} | {io} | "
                        f"{_escape_md_cell(st.primary_tool)} | `{st.execution_tier}` | "
                        f"`{st.hardware_fit}` | {fb} | {mcp_srv} |"
                    )

    if blueprint.recommended_mcps:
        lines.extend(
            [
                "",
                "## Recommended MCP Integrations (Opt-In)",
                "",
                "| Server | Purpose | Transport | Source / Notes |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for cfg in blueprint.recommended_mcps:
            src_parts = []
            safe_repo_url = _safe_md_url(cfg.repo_url)
            if safe_repo_url:
                src_parts.append(f"[Repository]({safe_repo_url})")
            if cfg.trust_note:
                src_parts.append(_escape_md_cell(cfg.trust_note))
            src_cell = " — ".join(src_parts) if src_parts else "—"
            lines.append(
                f"| `{_escape_md_cell(cfg.server_key)}` | {_escape_md_cell(cfg.purpose)} | "
                f"`{cfg.transport}` | {src_cell} |"
            )

        lines.extend(
            [
                "",
                "```json",
                json.dumps(mcp_json, indent=2, ensure_ascii=False),
                "```",
            ]
        )

    if blueprint.next_steps:
        lines.extend(["", "## Next Setup Steps (Requires Your Approval)", ""])
        for step in blueprint.next_steps:
            lines.append(f"- [ ] {step}")

    lines.append("")
    return "\n".join(lines)


def compose_blueprint(
    blueprint: ArchitectureBlueprint,
    *,
    save_to_path: str | Path | None = None,
    workspace_root: str | Path | None = None,
    overwrite: bool = False,
) -> BlueprintResult:
    """Validate, render, and optionally save a blueprint safely within workspace_root."""
    mcp_json = build_mcp_servers_json(blueprint.recommended_mcps)
    markdown = render_blueprint_markdown(blueprint, mcp_json)

    saved_str: str | None = None
    if save_to_path is not None:
        if workspace_root is None:
            raise ValueError("workspace_root is required when saving a blueprint to disk.")
        root = Path(workspace_root).expanduser().resolve()
        candidate = Path(save_to_path).expanduser()
        out_path = (
            (root / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
        )
        if not out_path.is_relative_to(root):
            raise ValueError(f"Refusing to write outside workspace_root ({root}): {out_path}")
        if out_path.suffix.lower() not in {".md", ".markdown"}:
            raise ValueError(
                f"Blueprint output path must end with '.md' or '.markdown', got: {out_path.name!r}"
            )
        if out_path.exists() and not overwrite:
            raise FileExistsError(
                f"Refusing to overwrite existing file without overwrite=True: {out_path}"
            )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
        saved_str = str(out_path)

    return BlueprintResult(
        blueprint=blueprint,
        markdown=markdown,
        mcp_servers_json=mcp_json,
        saved_path=saved_str,
    )
