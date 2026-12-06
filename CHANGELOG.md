# Changelog

All notable changes to **ScoutStack** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
