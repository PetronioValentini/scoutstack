"""Tests for ArchitectureBlueprint Markdown, Mermaid, and mcpServers JSON rendering."""

from __future__ import annotations

from pathlib import Path

from scoutstack.core.blueprint import compose_blueprint
from scoutstack.core.models import (
    ArchitectureBlueprint,
    RecommendedMcpConfig,
    StackLayerDecision,
    WorkflowPipeline,
    WorkflowStage,
)


def test_compose_blueprint_renders_markdown_mermaid_json_and_saves(tmp_path: Path) -> None:
    bp = ArchitectureBlueprint(
        project_name="VoxelQuest",
        goal="Build a 3D indie game with an AI-assisted 3D asset pipeline",
        target_platforms=["PC (Windows/Linux)"],
        hardware_summary="Windows amd64 | 32 GB RAM | RTX 5070 (8 GB VRAM)",
        stack_decisions=[
            StackLayerDecision(
                layer="Engine",
                choice="Godot 4",
                rationale="Lightweight, MIT licensed, strong C# and GDScript support.",
                alternatives_considered=["Unreal Engine 5", "Unity"],
                license_spdx="MIT",
                source_url="https://github.com/godotengine/godot",
            )
        ],
        workflows=[
            WorkflowPipeline(
                name="3D Character Asset Pipeline",
                description="Concept art to engine-ready GLB mesh.",
                stages=[
                    WorkflowStage(
                        order=1,
                        name="Concept & Multi-View",
                        input_artifact="Text Prompt",
                        output_artifact="Turnaround Sheet",
                        primary_tool="Flux + Multi-View",
                        execution_tier="cloud_notebook_oss",
                        hardware_fit="needs_cloud_or_api",
                        fallback_option="Local quantized Flux (8 GB VRAM)",
                        mcp_server="colab-mcp",
                    ),
                    WorkflowStage(
                        order=2,
                        name="Image-to-3D",
                        input_artifact="Turnaround Sheet",
                        output_artifact="Raw GLB Mesh",
                        primary_tool="Trellis.2 (Colab) / Tripo AI",
                        execution_tier="hybrid",
                        hardware_fit="needs_cloud_or_api",
                        fallback_option="Tripo AI API",
                        mcp_server="tripo-mcp",
                    ),
                    WorkflowStage(
                        order=3,
                        name="Cleanup & Rigging",
                        input_artifact="Raw GLB Mesh",
                        output_artifact="Game-Ready GLB",
                        primary_tool="Blender",
                        execution_tier="local_oss",
                        hardware_fit="fits_local",
                        mcp_server="blender-mcp",
                    ),
                ],
            )
        ],
        recommended_mcps=[
            RecommendedMcpConfig(
                server_key="blender",
                purpose="Automate mesh cleanup, UVs, and GLB export in Blender",
                transport="stdio",
                command="uvx",
                args=["blender-mcp"],
                repo_url="https://github.com/ahujasid/blender-mcp",
                trust_note="MIT, widely adopted community MCP",
            ),
            RecommendedMcpConfig(
                server_key="context7",
                purpose="Up-to-date Godot & library documentation",
                transport="http",
                url="https://mcp.context7.com/mcp",
            ),
        ],
        next_steps=["Install Blender locally", "Approve MCP servers to add to client config"],
    )

    out_file = tmp_path / "docs" / "scoutstack-blueprint.md"
    result = compose_blueprint(bp, save_to_path=out_file, workspace_root=tmp_path)

    assert result.saved_path == str(out_file.resolve())
    assert out_file.is_file()
    assert "```mermaid" in result.markdown
    assert "flowchart LR" in result.markdown
    assert "Concept & Multi-View" in result.markdown
    assert "blender-mcp" in result.markdown

    mcp_servers = result.mcp_servers_json["mcpServers"]
    assert isinstance(mcp_servers, dict)
    assert mcp_servers["blender"] == {"command": "uvx", "args": ["blender-mcp"]}
    assert mcp_servers["context7"] == {
        "url": "https://mcp.context7.com/mcp",
        "transport": "http",
    }

    import pytest

    # Non-markdown extension blocked
    with pytest.raises(ValueError, match=r"\.md"):
        compose_blueprint(bp, save_to_path=tmp_path / "bad_output.py", workspace_root=tmp_path)

    # Path traversal outside workspace_root blocked
    with pytest.raises(ValueError, match="outside workspace_root"):
        compose_blueprint(bp, save_to_path="../escape.md", workspace_root=tmp_path)

    # Overwrite blocked by default
    with pytest.raises(FileExistsError):
        compose_blueprint(bp, save_to_path=out_file, workspace_root=tmp_path)

    # Pipe character in rationale is escaped in Markdown table
    pipe_bp = bp.model_copy(
        update={
            "stack_decisions": [
                StackLayerDecision(
                    layer="Engine",
                    choice="Engine | Pro",
                    rationale="Fast | Lightweight\nMultiline",
                )
            ]
        }
    )
    rendered = compose_blueprint(pipe_bp).markdown
    assert r"Engine \| Pro" in rendered
    assert r"Fast \| Lightweight Multiline" in rendered

    # Unsafe URL schemes stripped; valid URLs with parens escaped; empty edge labels omitted
    edge_bp = ArchitectureBlueprint(
        project_name="SanitizeTest",
        goal="Verify URL and Mermaid edge sanitization",
        stack_decisions=[
            StackLayerDecision(
                layer="BadLink",
                choice="Evil",
                rationale="Should drop javascript scheme",
                source_url="javascript:alert(1)",
            ),
            StackLayerDecision(
                layer="GoodLink",
                choice="Wiki",
                rationale="Should escape parens",
                source_url="https://en.wikipedia.org/wiki/Rust_(programming_language)",
            ),
        ],
        workflows=[
            WorkflowPipeline(
                name="Flow",
                description="Test empty edge",
                stages=[
                    WorkflowStage(
                        order=1,
                        name="A",
                        input_artifact="In",
                        output_artifact="Mid",
                        primary_tool="T1",
                    ),
                    WorkflowStage(
                        order=2,
                        name="B",
                        input_artifact="",
                        output_artifact="Out",
                        primary_tool="T2",
                    ),
                ],
            )
        ],
    )
    sanitized_md = compose_blueprint(edge_bp).markdown
    assert "javascript:" not in sanitized_md
    assert "https://en.wikipedia.org/wiki/Rust_%28programming_language%29" in sanitized_md
    assert "S1 --> S2" in sanitized_md
    assert '-->|""|' not in sanitized_md
