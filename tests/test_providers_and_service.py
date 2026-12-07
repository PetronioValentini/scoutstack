"""End-to-end provider & service tests using respx and mocked yt-dlp/transcripts."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from scoutstack.core.cache import LocalCache
from scoutstack.core.config import Settings
from scoutstack.core.providers import youtube as yt_mod
from scoutstack.core.radar import ScoutStackService


def _make_service(tmp_path: Path) -> ScoutStackService:
    settings = Settings(cache_db_path=tmp_path / "cache.db")
    return ScoutStackService(settings=settings, cache=LocalCache(settings.cache_db_path))


def test_parse_video_id_variants() -> None:
    vid = "dQw4w9WgXcQ"
    assert yt_mod.parse_video_id(vid) == vid
    assert yt_mod.parse_video_id(f"https://www.youtube.com/watch?v={vid}&t=30s") == vid
    assert yt_mod.parse_video_id(f"https://youtu.be/{vid}") == vid
    assert yt_mod.parse_video_id(f"https://www.youtube.com/shorts/{vid}") == vid
    for bad in (
        "https://example.com/not-youtube",
        f"https://evil-youtu.be/{vid}",
        f"https://youtube.com.evil.com/watch?v={vid}",
    ):
        with pytest.raises(ValueError):
            yt_mod.parse_video_id(bad)


async def test_youtube_radar_filtering_and_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    today_ymd = datetime.now(UTC).strftime("%Y%m%d")
    calls = 0

    def fake_flat_search(
        query: str, fetch_count: int, *, timeout_seconds: float = 15.0
    ) -> list[dict[str, Any]]:
        nonlocal calls
        calls += 1
        return [
            {"id": "goodVid0001", "duration": 600},
            {"id": "shortVid002", "duration": 45},  # pre-filtered as Short
            {"id": "oldVid00003", "duration": 600},
        ]

    full_by_id: dict[str, dict[str, Any]] = {
        "goodVid0001": {
            "id": "goodVid0001",
            "title": "Modern Local 3D Generation Benchmark",
            "channel": "TechBench",
            "upload_date": today_ymd,
            "duration": 600,
            "view_count": 15000,
            "like_count": 900,
            "description": "00:00 Intro\n01:00 Demo\n03:00 Benchmarks\nhttps://github.com/org/mesh3d",
        },
        "oldVid00003": {
            "id": "oldVid00003",
            "title": "Ancient 2020 video",
            "channel": "OldChannel",
            "upload_date": "20200101",  # filtered out by window_days
            "duration": 600,
            "description": "",
        },
    }

    monkeypatch.setattr(yt_mod, "_run_ytdlp_flat_search", fake_flat_search)
    monkeypatch.setattr(
        yt_mod,
        "_fetch_single_video_info",
        lambda vid, timeout_seconds=15.0: full_by_id.get(vid),
    )
    service = _make_service(tmp_path)

    res1 = await service.search_youtube("3d mesh local", max_results=5, window_days=90)
    assert res1.cached is False
    assert res1.total_scanned == 3
    assert res1.filtered_out == 2
    assert len(res1.videos) == 1
    assert res1.top_links[0].canonical_id == "org/mesh3d"

    res2 = await service.search_youtube("3d mesh local", max_results=5, window_days=90)
    assert res2.cached is True
    assert calls == 1


async def test_batch_transcripts_and_visual_graceful_degradation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_fetch(video_id: str, langs: list[str]) -> tuple[str, list[Any]]:
        from scoutstack.core.models import TranscriptSnippet

        return (
            "en",
            [
                TranscriptSnippet(
                    start=10.0,
                    duration=3.0,
                    text="We benchmarked trimesh and mesh3d on an 8GB GPU.",
                    timestamp_url=yt_mod.build_timestamp_url(video_id, 10.0),
                )
            ],
        )

    monkeypatch.setattr(yt_mod, "_fetch_transcript_sync", fake_fetch)
    service = _make_service(tmp_path)

    batch1 = await service.get_transcripts(["goodVid0001"], keyword_filter="benchmark")
    assert batch1.succeeded == 1
    assert batch1.results[0].source == "youtube-transcript-api"
    assert batch1.used_gemini_digest is False

    # Second call should come directly from SQLite cache
    batch2 = await service.get_transcripts(["goodVid0001"])
    assert batch2.results[0].source == "cache"

    # Visual inspection without GEMINI_API_KEY should degrade gracefully
    vis = await service.inspect_video_segment(
        "goodVid0001",
        start_seconds=10,
        end_seconds=30,
        question="Read the benchmark table",
    )
    assert vis.available is False
    assert vis.error is not None and "GEMINI_API_KEY" in vis.error


@respx.mock
async def test_discover_and_audit_tools_end_to_end(tmp_path: Path) -> None:
    project_dir = tmp_path / "workspace"
    project_dir.mkdir()
    (project_dir / "pyproject.toml").write_text(
        '[project]\nname = "app"\nrequires-python = ">=3.11"\nlicense = { text = "MIT" }\n',
        encoding="utf-8",
    )

    now_iso = datetime.now(UTC).isoformat()

    respx.get("https://api.github.com/search/repositories").mock(
        return_value=httpx.Response(200, json={"items": [{"full_name": "acme/mesh3d"}]})
    )
    respx.get("https://api.github.com/repos/acme/mesh3d").mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "mesh3d",
                "full_name": "acme/mesh3d",
                "html_url": "https://github.com/acme/mesh3d",
                "description": "Fast local 3D mesh generator",
                "license": {"spdx_id": "MIT"},
                "stargazers_count": 3200,
                "open_issues_count": 12,
                "archived": False,
                "pushed_at": now_iso,
                "default_branch": "main",
                "language": "Python",
                "topics": ["3d", "mesh", "ai"],
            },
        )
    )
    respx.get("https://api.github.com/repos/acme/mesh3d/releases/latest").mock(
        return_value=httpx.Response(200, json={"tag_name": "v1.4.0"})
    )
    respx.get("https://raw.githubusercontent.com/acme/mesh3d/main/pyproject.toml").mock(
        return_value=httpx.Response(
            200,
            text='[project]\nrequires-python = ">=3.10"\ndependencies = ["torch>=2.5"]\n',
        )
    )
    respx.get("https://raw.githubusercontent.com/acme/mesh3d/main/README.md").mock(
        return_value=httpx.Response(
            200,
            text="# Mesh3D\nRuns locally on 6 GB VRAM.\n",
        )
    )
    respx.get("https://huggingface.co/api/models/acme/mesh3d-xl").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "acme/mesh3d-xl",
                "likes": 850,
                "downloads": 42000,
                "lastModified": now_iso,
                "pipeline_tag": "image-to-3d",
                "safetensors": {"total": 7_000_000_000},
                "tags": ["license:apache-2.0", "safetensors", "3d"],
            },
        )
    )
    respx.get("https://api.deps.dev/v3/systems/pypi/packages/trimesh").mock(
        return_value=httpx.Response(
            200,
            json={
                "versions": [
                    {
                        "versionKey": {"version": "4.6.0"},
                        "isDefault": True,
                        "publishedAt": now_iso,
                    }
                ]
            },
        )
    )
    respx.get("https://api.deps.dev/v3/systems/pypi/packages/trimesh/versions/4.6.0").mock(
        return_value=httpx.Response(
            200,
            json={
                "licenses": ["MIT"],
                "links": [{"label": "SOURCE_REPO", "url": "https://github.com/mikedh/trimesh"}],
            },
        )
    )

    service = _make_service(tmp_path)
    report = await service.discover_and_audit_tools(
        query="3d mesh",
        hf_models=["acme/mesh3d-xl"],
        packages=["pypi:trimesh"],
        project_path=str(project_dir),
        include_github_search=True,
        include_hf_search=False,
        video_mentions={"acme/mesh3d": ["v1", "v2"]},
        probe_gpu=False,
    )

    assert report.project_profile_used is True
    assert report.audited_count == 3
    by_id = {c.canonical_id: c for c in report.candidates}
    assert by_id["acme/mesh3d"].latest_release == "v1.4.0"
    assert any("6 GB VRAM" in n for n in by_id["acme/mesh3d"].hardware_notes)
    assert by_id["acme/mesh3d-xl"].license_spdx == "apache-2.0"
    assert any("7B params" in n and "GB VRAM" in n for n in by_id["acme/mesh3d-xl"].hardware_notes)
    assert by_id["pypi:trimesh"].license_spdx == "MIT"


def test_balanced_source_selection_preserves_hf_and_deps_dev() -> None:
    from scoutstack.core.models import CompatibilityCheck, ToolCandidateAudit
    from scoutstack.core.radar import _select_balanced_candidates

    gh_items = [
        ToolCandidateAudit(
            name=f"gh-{i}",
            source="github",
            canonical_id=f"org/gh-{i}",
            url=f"https://github.com/org/gh-{i}",
            stars_or_likes=5000 - i * 100,
            compatibility=CompatibilityCheck(status="recommended", score=98.0 - i),
        )
        for i in range(6)
    ]
    hf_items = [
        ToolCandidateAudit(
            name=f"hf-{i}",
            source="huggingface",
            canonical_id=f"org/hf-{i}",
            url=f"https://huggingface.co/org/hf-{i}",
            stars_or_likes=900 - i * 50,
            compatibility=CompatibilityCheck(status="compatible_with_caveats", score=70.0 - i),
        )
        for i in range(3)
    ]

    selected = _select_balanced_candidates([*gh_items, *hf_items], max_candidates=5)
    assert len(selected) == 5
    sources = {c.source for c in selected}
    assert {"github", "huggingface"}.issubset(sources)


async def test_transcript_falls_back_to_ytdlp_on_primary_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_primary(video_id: str, langs: list[str]) -> tuple[str, list[Any]]:
        raise RuntimeError("429 Too Many Requests")

    def working_ytdlp(
        video_id: str, langs: list[str], *, timeout_seconds: float = 15.0
    ) -> tuple[str, list[Any]]:
        from scoutstack.core.models import TranscriptSnippet

        return (
            "en",
            [
                TranscriptSnippet(
                    start=5.0,
                    duration=2.0,
                    text="Fallback transcript fetched cleanly via yt-dlp.",
                    timestamp_url=yt_mod.build_timestamp_url(video_id, 5.0),
                )
            ],
        )

    monkeypatch.setattr(yt_mod, "_fetch_transcript_sync", failing_primary)
    monkeypatch.setattr(yt_mod, "_fetch_transcript_via_ytdlp_sync", working_ytdlp)

    service = _make_service(tmp_path)
    batch = await service.get_transcripts(["dQw4w9WgXcQ"])
    assert batch.succeeded == 1
    assert batch.results[0].source == "yt-dlp"
    assert "Fallback transcript" in batch.results[0].snippets[0].text


def test_subtitle_parsers_json3_and_vtt() -> None:
    json3 = {
        "events": [
            {
                "tStartMs": 1500,
                "dDurationMs": 2000,
                "segs": [{"utf8": "Hello "}, {"utf8": "world"}],
            },
        ]
    }
    parsed_j = yt_mod._parse_json3_subtitles("dQw4w9WgXcQ", json3)
    assert len(parsed_j) == 1
    assert parsed_j[0].start == 1.5
    assert parsed_j[0].text == "Hello world"

    vtt = "WEBVTT\n\n00:00:02.500 --> 00:00:05.000\n<c>Benchmark</c> result\n"
    parsed_v = yt_mod._parse_vtt_subtitles("dQw4w9WgXcQ", vtt)
    assert len(parsed_v) == 1
    assert parsed_v[0].start == 2.5
    assert parsed_v[0].text == "Benchmark result"


@respx.mock
async def test_rate_limit_surfaces_warning_in_audit_report(tmp_path: Path) -> None:
    respx.get("https://api.github.com/search/repositories").mock(
        return_value=httpx.Response(403, json={"message": "API rate limit exceeded"})
    )
    service = _make_service(tmp_path)
    report = await service.discover_and_audit_tools(
        query="fast engine",
        include_github_search=True,
        include_hf_search=False,
    )
    assert report.audited_count == 0
    assert any("rate limit" in w.lower() and "GITHUB_TOKEN" in w for w in report.warnings)


@respx.mock
async def test_http_retry_recovers_from_transient_503() -> None:
    from scoutstack.core.http import get_with_retry

    route = respx.get("https://example.test/data").mock(
        side_effect=[
            httpx.Response(503, text="Service Unavailable"),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    async with httpx.AsyncClient() as client:
        resp = await get_with_retry(client, "https://example.test/data", base_delay_seconds=0.01)
    assert resp.status_code == 200
    assert route.call_count == 2


@respx.mock
async def test_github_audit_survives_raw_timeout_and_reads_requirements_txt(tmp_path: Path) -> None:
    now_iso = datetime.now(UTC).isoformat()
    respx.get("https://api.github.com/repos/org/gpu-req").mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "gpu-req",
                "full_name": "org/gpu-req",
                "html_url": "https://github.com/org/gpu-req",
                "description": "PyTorch repo with requirements.txt only",
                "license": {"spdx_id": "MIT"},
                "stargazers_count": 500,
                "open_issues_count": 3,
                "archived": False,
                "pushed_at": now_iso,
                "default_branch": "main",
                "language": "Python",
            },
        )
    )
    respx.get("https://api.github.com/repos/org/gpu-req/releases/latest").mock(
        return_value=httpx.Response(404)
    )
    respx.get("https://raw.githubusercontent.com/org/gpu-req/main/pyproject.toml").mock(
        side_effect=httpx.ConnectTimeout("timeout")
    )
    respx.get("https://raw.githubusercontent.com/org/gpu-req/main/requirements.txt").mock(
        return_value=httpx.Response(200, text="torch>=2.4\ndiffusers\n")
    )
    respx.get("https://raw.githubusercontent.com/org/gpu-req/main/README.md").mock(
        return_value=httpx.Response(200, text="Requires 16 GB VRAM and NVIDIA GPU required.")
    )

    service = _make_service(tmp_path)
    report = await service.discover_and_audit_tools(
        github_repos=["org/gpu-req"],
        include_github_search=False,
    )
    assert report.audited_count == 1
    notes = report.candidates[0].hardware_notes
    assert any("16 GB VRAM" in n for n in notes)
    assert any("CUDA-only" in n for n in notes)


@respx.mock
async def test_mcp_discovery_does_not_cache_partial_result_on_github_403(tmp_path: Path) -> None:
    from scoutstack.core.providers.mcp_registry import discover_mcp_servers_for_tools

    reg_route = respx.get("https://registry.modelcontextprotocol.io/v0/servers").mock(
        return_value=httpx.Response(
            200,
            json={
                "servers": [
                    {
                        "server": {
                            "name": "demo/tool-mcp",
                            "description": "Demo tool server",
                            "remotes": [{"url": "https://tool.example/mcp", "type": "http"}],
                        }
                    }
                ]
            },
        )
    )
    gh_route = respx.get("https://api.github.com/search/repositories").mock(
        side_effect=[
            httpx.Response(403, json={"message": "rate limit"}),
            httpx.Response(200, json={"items": []}),
        ]
    )
    settings = Settings(cache_db_path=tmp_path / "cache.db")
    cache = LocalCache(settings.cache_db_path)

    r1 = await discover_mcp_servers_for_tools(["tool"], settings=settings, cache=cache)
    assert r1.total_found == 1
    assert any("rate limit" in w.lower() for w in r1.warnings)

    # Because r1 had warnings, second call must NOT serve stale partial cache
    r2 = await discover_mcp_servers_for_tools(["tool"], settings=settings, cache=cache)
    assert r2.warnings == []
    assert reg_route.call_count == 2
    assert gh_route.call_count == 2


@respx.mock
async def test_hardening_path_traversal_release_timeout_and_short_mcp_query(tmp_path: Path) -> None:
    from scoutstack.core.providers.github import normalize_github_repo_id
    from scoutstack.core.providers.huggingface import normalize_hf_id
    from scoutstack.core.providers.mcp_registry import discover_mcp_servers_for_tools

    # Reject dot/dotdot path segments
    assert normalize_github_repo_id("../secret") is None
    assert normalize_github_repo_id("org/..") is None
    assert normalize_hf_id("org/..") is None
    assert normalize_hf_id("spaces/../repo") is None

    # GitHub audit survives /releases/latest ConnectTimeout + warns on malformed package specs
    now_iso = datetime.now(UTC).isoformat()
    respx.get("https://api.github.com/repos/org/resilient").mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "resilient",
                "full_name": "org/resilient",
                "html_url": "https://github.com/org/resilient",
                "license": {"spdx_id": "MIT"},
                "stargazers_count": 200,
                "pushed_at": now_iso,
                "default_branch": "main",
                "language": "Go",
            },
        )
    )
    respx.get("https://api.github.com/repos/org/resilient/releases/latest").mock(
        side_effect=httpx.ConnectTimeout("release endpoint timed out")
    )
    service = _make_service(tmp_path)
    report = await service.discover_and_audit_tools(
        github_repos=["org/resilient"],
        packages=["pypi:", "missingcolon"],
        include_github_search=False,
    )
    assert report.audited_count == 1
    assert report.candidates[0].canonical_id == "org/resilient"
    assert report.candidates[0].latest_release is None
    assert len(report.warnings) == 2

    # 2-char tool name ("go") queries Official MCP Registry
    reg_go = respx.get("https://registry.modelcontextprotocol.io/v0/servers").mock(
        return_value=httpx.Response(
            200,
            json={
                "servers": [
                    {
                        "server": {
                            "name": "acme/go-mcp",
                            "description": "Go language MCP server",
                            "remotes": [{"url": "https://go.example/mcp", "type": "http"}],
                        }
                    }
                ]
            },
        )
    )
    respx.get("https://api.github.com/search/repositories").mock(
        return_value=httpx.Response(200, json={"items": []})
    )
    mcp_res = await discover_mcp_servers_for_tools(
        ["go"], settings=service.settings, cache=service.cache
    )
    assert reg_go.call_count == 1
    assert mcp_res.total_found == 1
