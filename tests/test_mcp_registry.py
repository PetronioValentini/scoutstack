"""Tests for Official MCP Registry + GitHub MCP server discovery."""

from __future__ import annotations

from pathlib import Path

import httpx
import respx

from scoutstack.core.cache import LocalCache
from scoutstack.core.config import Settings
from scoutstack.core.providers.mcp_registry import discover_mcp_servers_for_tools


@respx.mock
async def test_discover_mcp_merges_registry_and_github_and_caches(tmp_path: Path) -> None:
    registry_route = respx.get("https://registry.modelcontextprotocol.io/v0/servers").mock(
        return_value=httpx.Response(
            200,
            json={
                "servers": [
                    {
                        "server": {
                            "name": "io.github.ahujasid/blender-mcp",
                            "description": "Control Blender directly via MCP.",
                            "version": "1.2.0",
                            "repository": {"url": "https://github.com/ahujasid/blender-mcp"},
                            "packages": [
                                {
                                    "registryType": "pypi",
                                    "identifier": "blender-mcp",
                                    "transport": {"type": "stdio"},
                                    "environmentVariables": [{"name": "BLENDER_HOST"}],
                                }
                            ],
                        }
                    }
                ]
            },
        )
    )
    gh_route = respx.get("https://api.github.com/search/repositories").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "name": "blender-mcp",
                        "full_name": "ahujasid/blender-mcp",
                        "html_url": "https://github.com/ahujasid/blender-mcp",
                        "description": "Blender MCP server",
                        "stargazers_count": 12500,
                        "language": "Python",
                        "license": {"spdx_id": "MIT"},
                        "pushed_at": "2026-11-20T00:00:00Z",
                        "archived": False,
                    },
                    {
                        "name": "blender-pro-mcp",
                        "full_name": "community/blender-pro-mcp",
                        "html_url": "https://github.com/community/blender-pro-mcp",
                        "description": "Community Blender MCP",
                        "stargazers_count": 140,
                        "language": "TypeScript",
                        "license": {"spdx_id": "Apache-2.0"},
                        "pushed_at": "2026-10-01T00:00:00Z",
                        "archived": False,
                    },
                ]
            },
        )
    )

    settings = Settings(cache_db_path=tmp_path / "cache.db")
    cache = LocalCache(settings.cache_db_path)

    report = await discover_mcp_servers_for_tools(
        ["blender"],
        settings=settings,
        cache=cache,
        limit_per_tool=5,
    )

    assert report.total_found == 2
    blender_hits = report.integrations_by_tool["blender"]
    # Official registry entry should rank first and be enriched with GitHub stars/license
    top = blender_hits[0]
    assert top.source == "official_registry"
    assert top.canonical_id == "ahujasid/blender-mcp"
    assert top.stars == 12500
    assert top.license_spdx == "MIT"
    assert top.install_hint == "uvx blender-mcp"
    assert "BLENDER_HOST" in top.required_env_vars

    # Second call must come from SQLite cache without hitting network again
    report2 = await discover_mcp_servers_for_tools(
        ["blender"],
        settings=settings,
        cache=cache,
        limit_per_tool=5,
    )
    assert report2.total_found == 2
    assert registry_route.call_count == 1
    assert gh_route.call_count == 1


@respx.mock
async def test_discover_mcp_reports_github_rate_limit_warning(tmp_path: Path) -> None:
    respx.get("https://registry.modelcontextprotocol.io/v0/servers").mock(
        return_value=httpx.Response(200, json={"servers": []})
    )
    respx.get("https://api.github.com/search/repositories").mock(
        return_value=httpx.Response(403, json={"message": "API rate limit exceeded"})
    )
    settings = Settings(cache_db_path=tmp_path / "cache.db")
    report = await discover_mcp_servers_for_tools(
        ["postgres"],
        settings=settings,
        cache=LocalCache(settings.cache_db_path),
    )
    assert report.total_found == 0
    assert any("rate limit" in w.lower() and "GITHUB_TOKEN" in w for w in report.warnings)
