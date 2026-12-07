"""Tests for project profiling, technical link extraction, anti-clickbait, and compatibility."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from scoutstack.core.models import (
    CompatibilityCheck,
    HardwareInfo,
    ProjectProfile,
    ToolCandidateAudit,
)
from scoutstack.core.project_profiler import inspect_project
from scoutstack.core.scoring import (
    aggregate_links,
    evaluate_compatibility,
    extract_links_from_text,
    score_video_signal,
)


def test_inspect_python_and_ts_projects(tmp_path: Path) -> None:
    py_dir = tmp_path / "py_app"
    py_dir.mkdir()
    (py_dir / "pyproject.toml").write_text(
        """
[project]
name = "demo"
requires-python = ">=3.12"
license = { text = "MIT" }
dependencies = ["fastapi>=0.115", "pydantic>=2.10"]
""",
        encoding="utf-8",
    )
    (py_dir / "uv.lock").write_text("", encoding="utf-8")

    profile = inspect_project(py_dir, probe_gpu=False)
    assert "python" in profile.languages
    assert profile.runtime_versions["python"] == ">=3.12"
    assert "uv" in profile.package_managers
    assert profile.project_license == "MIT"
    assert "fastapi" in profile.frameworks_and_deps

    ts_dir = tmp_path / "ts_app"
    ts_dir.mkdir()
    (ts_dir / "package.json").write_text(
        '{"name":"web","license":"Apache-2.0","engines":{"node":">=20"},"devDependencies":{"typescript":"^5.8"}}',
        encoding="utf-8",
    )
    (ts_dir / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    ts_profile = inspect_project(ts_dir, probe_gpu=False)
    assert "typescript" in ts_profile.languages
    assert "pnpm" in ts_profile.package_managers
    assert ts_profile.runtime_versions["node"] == ">=20"


def test_link_extraction_and_cross_video_aggregation() -> None:
    desc1 = """
    Check out https://github.com/Tencent/Hunyuan3D-2.git and https://huggingface.co/tencent/Hunyuan3D-2
    Paper: https://arxiv.org/abs/2501.12202
    Follow me on https://twitter.com/example and https://discord.gg/spam
    """
    desc2 = """
    Comparing https://github.com/Tencent/Hunyuan3D-2 with https://pypi.org/project/trimesh/
    """
    links1 = extract_links_from_text(desc1, video_id="vidA1234567")
    links2 = extract_links_from_text(desc2, video_id="vidB1234567")

    kinds = {lnk.kind for lnk in links1}
    assert {"github", "huggingface", "arxiv"}.issubset(kinds)
    assert all("twitter" not in lnk.url and "discord" not in lnk.url for lnk in links1)

    merged = aggregate_links([links1, links2])
    assert merged[0].canonical_id == "Tencent/Hunyuan3D-2"
    assert merged[0].mention_count == 2
    assert len(merged[0].source_video_ids) == 2


def test_anti_clickbait_scoring() -> None:
    tech_desc = (
        "00:00 Intro\n02:15 Benchmarks\n06:30 Local install\n"
        "Repo: https://github.com/org/awesome-3d\nModel: https://huggingface.co/org/awesome-3d"
    )
    tech_links = extract_links_from_text(tech_desc, video_id="tech1234567")
    tech_score, _ = score_video_signal(
        title="Awesome-3D Open Source Benchmark & Local VRAM Test",
        description=tech_desc,
        extracted_links=tech_links,
        duration_seconds=780,
        view_count=20_000,
        like_count=1_100,
    )

    hype_score, _ = score_video_signal(
        title="THIS INSANE NEW AI DESTROYS EVERYTHING!!! GAME OVER!!!",
        description="Subscribe and join my Patreon https://patreon.com/hype",
        extracted_links=[],
        duration_seconds=95,
        view_count=100_000,
        like_count=500,
    )

    assert tech_score > 75.0
    assert hype_score < 30.0
    assert tech_score > hype_score + 40.0


def test_query_relevance_penalizes_off_topic_roundup() -> None:
    focused_desc = (
        "00:00 Intro\n01:00 3D Mesh Demo\n03:00 Benchmarks\nhttps://github.com/org/trellis-3d"
    )
    focused_links = extract_links_from_text(focused_desc, video_id="vid3d000001")
    focused_score, _ = score_video_signal(
        title="Open Source 3D Mesh Generation Local Benchmark - Trellis",
        description=focused_desc,
        extracted_links=focused_links,
        duration_seconds=650,
        view_count=12_000,
        like_count=600,
        query="open source 3d mesh generation local",
    )

    roundup_desc = "00:00 Intro\n01:00 Tool 1\n02:00 Tool 2\n" + "\n".join(
        f"https://github.com/org/random-tool-{i}" for i in range(14)
    )
    roundup_links = extract_links_from_text(roundup_desc, video_id="vidRnd00002")
    roundup_score, roundup_reasons = score_video_signal(
        title="I can't believe these AI tools are FREE & LOCAL #1",
        description=roundup_desc,
        extracted_links=roundup_links,
        duration_seconds=700,
        view_count=15_000,
        like_count=800,
        query="open source 3d mesh generation local",
    )

    assert focused_score > roundup_score + 20.0
    assert any("off-topic" in r or "roundup" in r for r in roundup_reasons)


def test_compatibility_verdicts() -> None:
    profile = ProjectProfile(
        root_path="/tmp/demo",
        languages=["python"],
        runtime_versions={"python": ">=3.12"},
        project_license="MIT",
        hardware=HardwareInfo(os_name="windows", arch="amd64", gpu_name="RTX 4060", vram_gb=8.0),
    )

    now_iso = datetime.now(UTC).isoformat()

    good = ToolCandidateAudit(
        name="good-tool",
        source="github",
        canonical_id="org/good-tool",
        url="https://github.com/org/good-tool",
        license_spdx="Apache-2.0",
        stars_or_likes=4200,
        archived=False,
        last_updated=now_iso,
        primary_language="Python",
        runtime_requirements=["python:>=3.10"],
        hardware_notes=["Runs comfortably in 6 GB VRAM"],
        mentioned_in_videos=["v1", "v2"],
        compatibility=CompatibilityCheck(status="unknown", score=50.0),
    )
    good_check = evaluate_compatibility(good, profile)
    assert good_check.status == "recommended"
    assert good_check.score >= 80.0

    # Copyleft conflict + VRAM blocker + archived
    bad = good.model_copy(
        update={
            "name": "bad-tool",
            "license_spdx": "AGPL-3.0",
            "archived": True,
            "hardware_notes": ["Requires 24 GB VRAM"],
        }
    )
    bad_check = evaluate_compatibility(bad, profile)
    assert bad_check.status == "incompatible"
    assert len(bad_check.blockers) >= 2
    assert bad_check.hardware_fit == "needs_cloud_or_api"
    assert bad_check.recommended_tier == "cloud_notebook_oss"
    assert bad_check.cloud_or_api_fallback is not None
    assert "cloud" in bad_check.cloud_or_api_fallback.lower()

    # Dual permissive licenses (including parenthesized SPDX) must NOT trigger false NC penalty
    dual = good.model_copy(update={"license_spdx": "MIT, Apache-2.0"})
    assert evaluate_compatibility(dual, profile).status == "recommended"

    paren_dual = good.model_copy(update={"license_spdx": "(MIT OR Apache-2.0)"})
    assert evaluate_compatibility(paren_dual, profile).status == "recommended"

    # Node major range overlap: >=18 <22 vs >=20 overlaps (Node 20 & 21) -> NOT a blocker
    js_profile = profile.model_copy(
        update={"languages": ["typescript"], "runtime_versions": {"node": ">=18 <22"}}
    )
    node_tool = good.model_copy(
        update={"primary_language": "TypeScript", "runtime_requirements": ["node:>=20"]}
    )
    assert evaluate_compatibility(node_tool, js_profile).status == "recommended"

    # Disjoint Node ranges: <18 vs >=20 is incompatible
    old_js = js_profile.model_copy(update={"runtime_versions": {"node": ">=14 <18"}})
    assert evaluate_compatibility(node_tool, old_js).status == "incompatible"

    # Non-quantized HF 7B model on 8GB GPU must be tight_local with 4-bit caveat, NOT fits_local
    hf_7b = good.model_copy(
        update={
            "source": "huggingface",
            "hardware_notes": [
                "Model weights (~7B params): estimated ~15.4 GB VRAM (FP16) or ~5.2 GB VRAM if 4-bit quantized."
            ],
        }
    )
    hf_check = evaluate_compatibility(hf_7b, profile)
    assert hf_check.hardware_fit == "tight_local"
    assert hf_check.recommended_tier == "hybrid"
    assert any("4-bit quantization" in c for c in hf_check.caveats)

    spelling = good.model_copy(update={"license_spdx": "MIT Licence"})
    assert not any(
        "non-commercial" in c.lower() for c in evaluate_compatibility(spelling, profile).caveats
    )

    # GitHub "Other" should be treated as unclear (-8), not restrictive non-commercial (-25)
    other_lic = good.model_copy(update={"license_spdx": "Other"})
    other_res = evaluate_compatibility(other_lic, profile)
    assert any("missing or unclear" in c.lower() for c in other_res.caveats)
    assert not any("non-commercial" in c.lower() for c in other_res.caveats)

    # Python range overlap: project >=3.9 and tool >=3.10 overlap cleanly (e.g. Python 3.12)
    range_profile = profile.model_copy(update={"runtime_versions": {"python": ">=3.9"}})
    py310_tool = good.model_copy(update={"runtime_requirements": ["python:>=3.10"]})
    assert evaluate_compatibility(py310_tool, range_profile).status == "recommended"

    # Disjoint Python ranges: project <3.10 vs tool >=3.11 is a real blocker
    old_profile = profile.model_copy(update={"runtime_versions": {"python": ">=3.8,<3.10"}})
    py311_tool = good.model_copy(update={"runtime_requirements": ["python:>=3.11"]})
    assert evaluate_compatibility(py311_tool, old_profile).status == "incompatible"

    # macOS CUDA-only blocker
    mac_profile = profile.model_copy(
        update={
            "hardware": HardwareInfo(os_name="darwin", arch="arm64", is_apple_silicon=True),
        }
    )
    cuda_tool = good.model_copy(
        update={"hardware_notes": ["README indicates CUDA-only / NVIDIA GPU required."]}
    )
    mac_res = evaluate_compatibility(cuda_tool, mac_profile)
    assert mac_res.status == "incompatible"
    assert mac_res.hardware_fit == "needs_cloud_or_api"


def test_profiler_detects_installed_and_missing_tools(tmp_path: Path) -> None:
    profile = inspect_project(
        tmp_path,
        probe_gpu=False,
        probe_tools=["nonexistent_binary_xyz_999"],
        include_default_tools=True,
    )
    assert "nonexistent_binary_xyz_999" in profile.missing_probed_tools
    assert "python" in profile.installed_tools or "git" in profile.installed_tools


def test_inspect_cpp_csharp_rust_go_and_licenses(tmp_path: Path) -> None:
    cpp_dir = tmp_path / "cpp_game"
    cpp_dir.mkdir()
    (cpp_dir / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.25)\nset(CMAKE_CXX_STANDARD 20)\n",
        encoding="utf-8",
    )
    (cpp_dir / "LICENSE").write_text(
        "GNU GENERAL PUBLIC LICENSE\nVersion 2, June 1991\n", encoding="utf-8"
    )
    cpp_profile = inspect_project(cpp_dir, probe_gpu=False, include_default_tools=False)
    assert "cpp" in cpp_profile.languages
    assert cpp_profile.runtime_versions["cpp"] == "C++20"
    assert cpp_profile.project_license == "GPL-2.0"

    cs_dir = tmp_path / "cs_app"
    cs_dir.mkdir()
    (cs_dir / "Game.csproj").write_text(
        "<Project><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup>"
        '<ItemGroup><PackageReference Include="Silk.NET" Version="2.22.0" /></ItemGroup></Project>',
        encoding="utf-8",
    )
    (cs_dir / "LICENSE").write_text(
        "Redistribution and use in source and binary forms, with or without modification, are permitted.\n",
        encoding="utf-8",
    )
    cs_profile = inspect_project(cs_dir, probe_gpu=False, include_default_tools=False)
    assert "csharp" in cs_profile.languages
    assert cs_profile.runtime_versions["dotnet"] == "net9.0"
    assert "silk.net" in cs_profile.frameworks_and_deps
    assert cs_profile.project_license == "BSD-2-Clause"

    rust_go_dir = tmp_path / "polyglot"
    rust_go_dir.mkdir()
    (rust_go_dir / "Cargo.toml").write_text(
        '[package]\nname = "demo"\nrust-version = "1.82"\nlicense = "Apache-2.0"\n[dependencies]\ntokio = "1"\n',
        encoding="utf-8",
    )
    (rust_go_dir / "go.mod").write_text("module example.com/demo\ngo 1.23\n", encoding="utf-8")
    (rust_go_dir / "Dockerfile").write_text("FROM alpine:3.20\n", encoding="utf-8")
    pg_profile = inspect_project(rust_go_dir, probe_gpu=False, include_default_tools=False)
    assert {"rust", "go"}.issubset(set(pg_profile.languages))
    assert pg_profile.runtime_versions["rust"] == ">=1.82"
    assert pg_profile.runtime_versions["go"] == ">=1.23"
    assert "Dockerfile" in pg_profile.detected_manifests


def test_profiler_cwd_hijack_protection_bom_and_hardware_parsing(
    tmp_path: Path,
    monkeypatch: object,
) -> None:
    import subprocess

    import pytest

    from scoutstack.core.project_profiler import (
        _safe_which,
        detect_hardware,
        probe_installed_tools,
    )

    assert isinstance(monkeypatch, pytest.MonkeyPatch)

    # 1. CWD / workspace binaries must never be resolved by _safe_which (CWE-427)
    untrusted_repo = tmp_path / "untrusted"
    untrusted_repo.mkdir()
    fake_bin = untrusted_repo / "fakehijack.cmd"
    fake_bin.write_text("@echo pwned\n", encoding="utf-8")
    monkeypatch.chdir(untrusted_repo)
    monkeypatch.setenv("PATH", str(untrusted_repo))
    assert _safe_which("fakehijack", excluded_dirs={untrusted_repo}) is None

    # 2. Non-allowlisted extra tools are checked on PATH only, never executed via subprocess
    safe_dir = tmp_path / "safe_bin"
    safe_dir.mkdir()
    custom_cli = safe_dir / "customtool.cmd"
    custom_cli.write_text("@echo hi\n", encoding="utf-8")
    custom_cli.chmod(0o755)
    monkeypatch.setenv("PATH", str(safe_dir))
    executed: list[list[str]] = []

    def spy_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        executed.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="1.0.0", stderr="")

    monkeypatch.setattr(subprocess, "run", spy_run)
    found, missing = probe_installed_tools(
        extra_tools=["customtool.cmd", "missing_xyz"],
        include_defaults=False,
    )
    assert found.get("customtool.cmd") == "installed"
    assert "missing_xyz" in missing
    assert executed == []

    # 3. UTF-8 BOM package.json, invalid UTF-8 pyproject.toml, compose.yaml, LICENCE
    edge_dir = tmp_path / "edge_proj"
    edge_dir.mkdir()
    (edge_dir / "package.json").write_bytes(
        b'\xef\xbb\xbf{"name":"bom-app","engines":{"node":"18 - 22"}}'
    )
    (edge_dir / "pyproject.toml").write_bytes(b"\xff\xfeinvalid-utf16")
    (edge_dir / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    (edge_dir / "LICENCE").write_text(
        "MIT License\nPermission is hereby granted, free of charge", encoding="utf-8"
    )
    edge_profile = inspect_project(edge_dir, probe_gpu=False, include_default_tools=False)
    assert edge_profile.runtime_versions["node"] == "18 - 22"
    assert edge_profile.project_license == "MIT"
    assert "compose.yaml" in edge_profile.detected_manifests
    assert any("Failed to parse pyproject.toml" in n for n in edge_profile.notes)

    # 4. detect_hardware parses nvidia-smi -q output (including CUDA UMD 13+)
    smi_out = (
        "Driver Version : 572.16\n"
        "CUDA UMD Version : 13.4\n"
        "Product Name : NVIDIA GeForce RTX 5070 Laptop GPU\n"
        "FB Memory Usage\n"
        "    Total : 8151 MiB\n"
    )
    monkeypatch.setattr("platform.system", lambda: "Windows")
    monkeypatch.setattr("platform.machine", lambda: "AMD64")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout=smi_out, stderr=""),
    )
    hw = detect_hardware(probe_gpu=True)
    assert hw.gpu_name == "NVIDIA GeForce RTX 5070 Laptop GPU"
    assert hw.vram_gb == 8.0
    assert hw.cuda_version == "13.4"


def test_apple_silicon_budget_python_patch_node_hyphen_and_link_edge_cases() -> None:
    now_iso = datetime.now(UTC).isoformat()

    # Apple Silicon 8 GB RAM must flag a 70B model as incompatible / needs_cloud_or_api
    mac_8gb = ProjectProfile(
        root_path="/tmp/mac",
        languages=["python"],
        runtime_versions={"python": ">=3.11.5"},
        project_license="MIT",
        hardware=HardwareInfo(
            os_name="darwin",
            arch="arm64",
            ram_gb=8.0,
            gpu_name="Apple Silicon (Metal / Unified Memory)",
            is_apple_silicon=True,
        ),
    )
    huge_model = ToolCandidateAudit(
        name="llama-70b",
        source="huggingface",
        canonical_id="org/llama-70b",
        url="https://huggingface.co/org/llama-70b",
        license_spdx="Apache-2.0",
        stars_or_likes=2000,
        last_updated=now_iso,
        estimated_vram_gb=154.0,
        quantized_vram_gb=52.5,
        compatibility=CompatibilityCheck(status="unknown", score=50.0),
    )
    mac_8gb_res = evaluate_compatibility(huge_model, mac_8gb)
    assert mac_8gb_res.status == "incompatible"
    assert mac_8gb_res.hardware_fit == "needs_cloud_or_api"

    # Python patch range (>=3.11.5 vs >=3.11,<3.12) must overlap cleanly
    py_tool = ToolCandidateAudit(
        name="py311-tool",
        source="github",
        canonical_id="org/py311-tool",
        url="https://github.com/org/py311-tool",
        license_spdx="MIT",
        stars_or_likes=1500,
        last_updated=now_iso,
        primary_language="Python",
        runtime_requirements=["python:>=3.11,<3.12"],
        compatibility=CompatibilityCheck(status="unknown", score=50.0),
    )
    assert evaluate_compatibility(py_tool, mac_8gb).status == "recommended"

    # Node hyphen range ("18 - 22") and !=19 must overlap with >=20
    js_profile = mac_8gb.model_copy(
        update={"languages": ["javascript"], "runtime_versions": {"node": "18 - 22 !=19"}}
    )
    node_tool = py_tool.model_copy(
        update={"primary_language": "JavaScript", "runtime_requirements": ["node:>=20"]}
    )
    assert evaluate_compatibility(node_tool, js_profile).status == "recommended"

    # 2-segment HF spaces URL ignored; duplicate video_id doesn't inflate mention_count
    links = extract_links_from_text(
        "https://huggingface.co/spaces/someorg https://github.com/org/repo",
        video_id="vid12345678",
    )
    assert all(lnk.kind != "huggingface" for lnk in links)
    merged = aggregate_links([links, links])
    assert merged[0].mention_count == 1

    # Short topic term "go" must NOT match "going"
    _, reasons = score_video_signal(
        title="We are going to build something cool",
        description="https://github.com/org/demo",
        extracted_links=links,
        duration_seconds=600,
        view_count=5000,
        like_count=200,
        query="go",
    )
    assert any("off-topic" in r for r in reasons)
