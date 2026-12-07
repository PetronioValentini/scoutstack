# Changelog

All notable changes to **ScoutStack** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.1] - 2026-12-07

### Added
- **Terminal Demo GIF:** Embedded crisp VHS terminal demo (`assets/demo.gif`) in `README.md` with PyPI-ready absolute GitHub asset and documentation links.
- **Apple Silicon Unified Memory Budgeting:** Evaluates model VRAM requirements against an effective unified-memory budget (`~70%` of system RAM) on Apple Silicon instead of bypassing memory checks.
- **Structured VRAM Contract:** Added `estimated_vram_gb` and `quantized_vram_gb` fields to `ToolCandidateAudit` (with distinct FP8 vs. 4-bit multipliers) and typed `DoctorReport` models for `scoutstack doctor`.
- **Lean PyPI sdist & Python 3.14 Support:** Excluded `assets/`, `.github/`, and `uv.lock` from sdist archives and added `Python :: 3.14` classifier.

### Security & Fixes
- **Windows CWD Binary Hijack Mitigation (CWE-427):** Sanitized `PATH` resolution in `probe_installed_tools`, capped `probe_tools` at 20, preserved POSIX case sensitivity, and restricted `--version` execution to a safe CLI allowlist.
- **Strict Input & Output Sanitization:** Enforced exact YouTube hostname allowlists, rejected `.`/`..` path segments in GitHub/Hugging Face normalizers, bounded raw GitHub manifest/README downloads to 64 KB via streaming, escaped Markdown/Mermaid URLs and empty edge labels, and added case-insensitive `</untrusted_transcript>` escaping + visual prompt-injection rules in `GeminiAnalyzer`.
- **Compatibility, Cache & Resilience Fixes:** Enforced expiry filtering inside FTS5 transcript search, fixed Python patch-range (`>=3.11.5`) and Node hyphen/`!=` range overlap checks, guarded optional GitHub `/releases/latest` calls and Gemini `None` responses, added `threading.Lock` around lazy Gemini client init, and passed `version=__version__` to `FastMCP`.
- **Windows Console & CLI Polish:** Removed production `assert` statements, added UTF-8 BOM + `UnicodeDecodeError` handling for manifests, fixed Windows `cp437`/`cp850` console output, fixed `install-skills --force` status reporting, and added clean `stderr` error handling.
- **CI/CD Supply-Chain Hardening:** Scoped minimal `permissions: { contents: read }`, `persist-credentials: false`, `ruff format --check .`, release-tag version verification, and sdist smoke tests.

## [0.2.0] - 2026-12-06

### Added
- **Interactive Stack, Workflow & MCP Architect Skill (`scoutstack-architect`):** Domain-agnostic, tool-neutral progressive Q&A protocol with fast-track support, 3-tier execution guidance (*Local OSS*, *Cloud GPU/Notebook*, *Commercial API*), and opt-in MCP wiring.
- **Official MCP Registry + GitHub MCP Discovery (`discover_mcp_integrations`):** Zero-API-key lookup with word-boundary filtering, deduplication, rate-limit warnings, and anti-cache-poisoning safeguards.
- **Read-Only Architecture Blueprint Renderer (`compose_architecture_blueprint`):** Generates GitHub-Flavored Markdown with Mermaid workflow diagrams and ready-to-paste `mcpServers` JSON snippets.
- **CLI Subcommands:** `scoutstack install-skills` (installs bundled `SKILL.md` files into `.agents/skills`, `.claude/skills`, `.cursor/skills`, or a custom directory) and `scoutstack doctor` (hardware, workspace, cache, and upgrade diagnostics).
- **Enhanced Local Environment Profiler:** System RAM detection, single-call `nvidia-smi -q` (GPU/VRAM/CUDA UMD 13+), installed local CLI probing, and C/C++ (`CMakeLists.txt`) + C#/.NET (`*.csproj`) manifest detection.
- **Real VRAM Estimation & Multi-Tier Hardware Fit:** Hugging Face parameter-based VRAM estimation (FP16 vs. 4-bit quantized) and GitHub GPU README probing (with `requirements.txt` fallback).
- **Resilient Networking & Transcripts:** Shared exponential-backoff HTTP retries (`core/http.py`), two-phase parallel `yt-dlp` radar search (`task=True`), and in-memory `yt-dlp` (`json3`/`vtt`) transcript fallback.
- **CI & Packaging Hardening:** Optional `[gemini]` extra (`google-genai`), single-source `skills/` bundled into wheels by Hatchling, multi-Python CI (`ruff`, `mypy`, `pytest`, clean-venv wheel smoke test) on Node 24-native GitHub Actions, and automated PyPI Trusted Publishing workflow.

### Security & Fixes
- Removed arbitrary disk writes from MCP blueprint tool; enforced `workspace_root` containment and no-overwrite guard on core Python API.
- Fixed SQLite connection lifecycle (`conn.close()` guaranteed), subquery-based expiry pruning, and Unicode FTS5 tokenization for accented languages (PT/ES).
- Fixed license compatibility false positives (`NC`/`Other`, parenthesized & dual SPDX licenses) and Python/Node version range overlap checks.
- Removed module import-time server instantiation and added anti-prompt-injection transcript delimitation in optional Gemini digests.

## [0.1.0] - 2026-12-06

### Added
- Initial local FastMCP 4.2 STDIO server (`uvx`) with `SkillsDirectoryProvider`, MCP 2.0 `TasksExtension`, SQLite WAL + FTS5 local cache, YouTube anti-clickbait radar, batch transcript fetching, GitHub + Hugging Face + `deps.dev` auditing, optional Gemini pre-digestion & visual segment inspection, and the `scoutstack-radar` Skill.
