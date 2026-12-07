"""CLI entrypoint for ScoutStack (`uvx scoutstack`, `install-skills`, `doctor`)."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

from scoutstack import __version__
from scoutstack.core.config import load_settings
from scoutstack.core.models import (
    DoctorCacheSummary,
    DoctorProjectSummary,
    DoctorReport,
    DoctorUpgradesSummary,
)
from scoutstack.core.radar import ScoutStackService
from scoutstack.server import _resolve_skills_dir, create_server

_TARGET_DIRS: dict[str, Path] = {
    "claude": Path(".claude") / "skills",
    "cursor": Path(".cursor") / "skills",
    "agents": Path(".agents") / "skills",
}


def install_skills(
    *,
    target: str = "agents",
    global_install: bool = False,
    custom_dir: str | Path | None = None,
    base_dir: Path | None = None,
    force: bool = False,
) -> list[dict[str, str]]:
    """Copy bundled ScoutStack skills into client skill directories safely."""
    source_root = _resolve_skills_dir()
    if not source_root.is_dir():
        raise FileNotFoundError(f"Bundled skills directory not found: {source_root}")

    skill_dirs = sorted(
        p for p in source_root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()
    )
    if not skill_dirs:
        raise FileNotFoundError(f"No SKILL.md files found under: {source_root}")

    destinations: list[Path] = []
    if custom_dir is not None:
        destinations.append(Path(custom_dir).expanduser().resolve())
    else:
        anchor = Path.home() if global_install else (base_dir or Path.cwd()).resolve()
        selected_targets = list(_TARGET_DIRS.keys()) if target == "all" else [target]
        for key in selected_targets:
            if key not in _TARGET_DIRS:
                raise ValueError(f"Unsupported skill target: {key!r}")
            destinations.append(anchor / _TARGET_DIRS[key])

    actions: list[dict[str, str]] = []
    for dest_root in destinations:
        dest_root.mkdir(parents=True, exist_ok=True)
        for src_skill in skill_dirs:
            dst_skill = dest_root / src_skill.name
            dst_file = dst_skill / "SKILL.md"
            existed = dst_file.exists()
            if existed and not force:
                actions.append(
                    {
                        "skill": src_skill.name,
                        "path": str(dst_file),
                        "status": "skipped",
                    }
                )
                continue
            dst_skill.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_skill / "SKILL.md", dst_file)
            actions.append(
                {
                    "skill": src_skill.name,
                    "path": str(dst_file),
                    "status": "updated" if existed else "installed",
                }
            )
    return actions


def collect_doctor_report(project_path: str = ".", *, probe_gpu: bool = True) -> DoctorReport:
    """Collect local environment, hardware, cache, skills, and upgrade diagnostics."""
    settings = load_settings()
    service = ScoutStackService(settings=settings)
    profile = service.profile_project(project_path, probe_gpu=probe_gpu)
    skills_dir = _resolve_skills_dir()
    bundled_skills = (
        sorted(p.name for p in skills_dir.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
        if skills_dir.is_dir()
        else []
    )
    try:
        gemini_sdk_installed = importlib.util.find_spec("google.genai") is not None
    except ModuleNotFoundError:
        gemini_sdk_installed = False

    return DoctorReport(
        version=__version__,
        bundled_skills=bundled_skills,
        skills_dir=str(skills_dir),
        project=DoctorProjectSummary(
            root_path=profile.root_path,
            languages=profile.languages,
            runtime_versions=profile.runtime_versions,
            project_license=profile.project_license,
            installed_tools=profile.installed_tools,
        ),
        hardware=profile.hardware,
        cache=DoctorCacheSummary(
            db_path=str(settings.cache_db_path),
            stats=service.cache.stats(),
        ),
        optional_upgrades=DoctorUpgradesSummary(
            gemini_api_key_set=settings.has_gemini,
            gemini_sdk_installed=gemini_sdk_installed,
            gemini_ready=settings.has_gemini and gemini_sdk_installed,
            github_token_set=settings.has_github_token,
            hf_token_set=settings.has_hf_token,
        ),
    )


def _format_doctor_text(report: DoctorReport) -> str:
    hw = report.hardware
    proj = report.project
    cache = report.cache
    upg = report.optional_upgrades

    gpu_desc = hw.gpu_name or "None detected"
    if hw.vram_gb is not None:
        gpu_desc = f"{gpu_desc} ({hw.vram_gb} GB VRAM"
        if hw.cuda_version:
            gpu_desc += f", CUDA {hw.cuda_version}"
        gpu_desc += ")"

    ram_desc = f"{hw.ram_gb} GB" if hw.ram_gb is not None else "unknown"
    skills_str = ", ".join(report.bundled_skills) if report.bundled_skills else "none"
    langs_str = ", ".join(proj.languages) if proj.languages else "none detected"
    kv_n = cache.stats.get("kv_entries", 0)
    tr_n = cache.stats.get("cached_transcripts", 0)

    lines = [
        f"ScoutStack v{report.version} -- Environment Doctor",
        f"  Skills bundled : {skills_str}",
        f"  OS / Arch      : {hw.os_name} / {hw.arch}",
        f"  System RAM     : {ram_desc}",
        f"  GPU            : {gpu_desc}",
        f"  Workspace      : {proj.root_path}",
        f"  Project Stack  : {langs_str} (license: {proj.project_license or 'unknown'})",
        f"  SQLite Cache   : {cache.db_path} ({kv_n} kv, {tr_n} transcripts)",
        "  Optional Upgrades:",
        f"    - Gemini     : {'READY' if upg.gemini_ready else 'inactive'} "
        f"(key={'set' if upg.gemini_api_key_set else 'unset'}, "
        f"sdk={'installed' if upg.gemini_sdk_installed else 'missing -- install scoutstack[gemini]'})",
        f"    - GITHUB_TOKEN : {'set (5,000 req/h)' if upg.github_token_set else 'unset (60 req/h anonymous)'}",
        f"    - HF_TOKEN     : {'set' if upg.hf_token_set else 'unset (public API)'}",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scoutstack",
        description="ScoutStack: project-aware open-source tool discovery & compatibility radar MCP server.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"scoutstack {__version__}",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "http", "sse"),
        default="stdio",
        help="MCP transport mode when starting the server (default: stdio).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host for HTTP/SSE transport (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port for HTTP/SSE transport (default: 8000).",
    )

    subparsers = parser.add_subparsers(dest="command")

    inst = subparsers.add_parser(
        "install-skills",
        help="Install bundled ScoutStack Agent Skills (SKILL.md) into a client skills folder.",
    )
    inst.add_argument(
        "--target",
        choices=("agents", "claude", "cursor", "all"),
        default="agents",
        help="Client skills folder convention (default: agents -> .agents/skills).",
    )
    inst.add_argument(
        "--global",
        dest="global_install",
        action="store_true",
        help="Install into the user home directory (~/.agents/skills, ~/.claude/skills, etc.).",
    )
    inst.add_argument(
        "--dir",
        dest="custom_dir",
        default=None,
        help="Install into an explicit custom directory instead of --target.",
    )
    inst.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing SKILL.md files if already present.",
    )

    doc = subparsers.add_parser(
        "doctor",
        help="Inspect detected hardware, workspace profile, SQLite cache, skills, and optional upgrades.",
    )
    doc.add_argument(
        "--path",
        default=".",
        help="Workspace directory to profile (default: current directory).",
    )
    doc.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Output machine-readable JSON.",
    )
    doc.add_argument(
        "--no-gpu",
        action="store_true",
        help="Skip GPU probing.",
    )

    return parser


def _configure_stdio_streams() -> None:
    """Ensure CLI output never crashes with UnicodeEncodeError on legacy Windows codepages."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            with contextlib.suppress(OSError, ValueError):
                reconfigure(errors="replace")


def main(argv: list[str] | None = None) -> int:
    _configure_stdio_streams()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "install-skills":
            results = install_skills(
                target=args.target,
                global_install=args.global_install,
                custom_dir=args.custom_dir,
                force=args.force,
            )
            for item in results:
                print(f"[{item['status']:9s}] {item['skill']} -> {item['path']}")
            return 0

        if args.command == "doctor":
            report = collect_doctor_report(args.path, probe_gpu=not args.no_gpu)
            if args.as_json:
                print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
            else:
                print(_format_doctor_text(report))
            return 0
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    server = create_server()
    if args.transport == "stdio":
        server.run(transport="stdio")
    else:
        server.run(transport=args.transport, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
