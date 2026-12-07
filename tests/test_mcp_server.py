"""FastMCP 4 in-memory protocol smoke tests (tools, task=True tools, resources, and skills)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from fastmcp import Client

from scoutstack import __version__
from scoutstack.core.config import Settings
from scoutstack.core.providers import youtube as yt_mod
from scoutstack.server import create_server


@respx.mock
async def test_fastmcp_server_exposes_tools_tasks_status_and_skills(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = create_server(Settings(cache_db_path=tmp_path / "mcp-test.db"))
    assert server.version == __version__

    # Mock transcript fetch and GitHub search for task=True tool verification
    def fake_fetch(video_id: str, langs: list[str]) -> tuple[str, list[Any]]:
        from scoutstack.core.models import TranscriptSnippet

        return (
            "en",
            [
                TranscriptSnippet(
                    start=12.0,
                    duration=3.0,
                    text="ScoutStack verifies benchmark latency and VRAM.",
                    timestamp_url=yt_mod.build_timestamp_url(video_id, 12.0),
                )
            ],
        )

    monkeypatch.setattr(yt_mod, "_fetch_transcript_sync", fake_fetch)
    respx.get("https://api.github.com/search/repositories").mock(
        return_value=httpx.Response(200, json={"items": []})
    )

    async with Client(server) as client:
        tools = await client.list_tools()
        tool_names = {t.name for t in tools}
        assert {
            "inspect_project_profile",
            "search_youtube_radar",
            "get_transcripts",
            "discover_and_audit_tools",
            "inspect_video_segment",
            "discover_mcp_integrations",
            "compose_architecture_blueprint",
            "search_cached_transcripts",
        }.issubset(tool_names)

        resources = await client.list_resources()
        resource_uris = {str(r.uri) for r in resources}
        assert "scoutstack://status" in resource_uris
        assert any("scoutstack-radar" in uri for uri in resource_uris)
        assert any("scoutstack-architect" in uri for uri in resource_uris)

        # Read status resource
        status_contents = await client.read_resource("scoutstack://status")
        status_payload = json.loads(status_contents[0].text)
        assert "cache_stats" in status_payload

        # Call inspect_project_profile over MCP against this workspace
        res = await client.call_tool(
            "inspect_project_profile",
            {"project_path": str(Path(__file__).resolve().parents[1]), "probe_gpu": False},
        )
        assert res.data is not None
        assert "python" in res.data.languages

        # Call task=True tool: get_transcripts
        tr_res = await client.call_tool(
            "get_transcripts",
            {"video_ids_or_urls": ["dQw4w9WgXcQ"]},
        )
        assert tr_res.data is not None
        assert tr_res.data.succeeded == 1

        # Call search_cached_transcripts (FTS5 over transcript just cached)
        fts_res = await client.call_tool(
            "search_cached_transcripts",
            {"query": "benchmark VRAM", "limit": 5},
        )
        assert fts_res.structured_content is not None or fts_res.content

        # Call task=True tool: discover_and_audit_tools
        audit_res = await client.call_tool(
            "discover_and_audit_tools",
            {"query": "demo", "include_github_search": True, "include_hf_search": False},
        )
        assert audit_res.data is not None
        assert audit_res.data.audited_count == 0

        # Call compose_architecture_blueprint (read-only over MCP)
        bp_res = await client.call_tool(
            "compose_architecture_blueprint",
            {
                "blueprint": {
                    "project_name": "DemoApp",
                    "goal": "Build a modern app",
                    "target_platforms": ["Web"],
                }
            },
        )
        assert bp_res.data is not None
        assert "# DemoApp" in bp_res.data.markdown
        assert bp_res.data.saved_path is None

        # Call inspect_video_segment without GEMINI_API_KEY -> graceful structured response
        vis = await client.call_tool(
            "inspect_video_segment",
            {
                "video_id_or_url": "dQw4w9WgXcQ",
                "start_seconds": 5,
                "end_seconds": 20,
                "question": "What benchmark is shown?",
            },
        )
        assert vis.data is not None
        assert vis.data.available is False
