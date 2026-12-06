# ScoutStack

[![CI](https://github.com/PetronioValentini/scoutstack/actions/workflows/ci.yml/badge.svg)](https://github.com/PetronioValentini/scoutstack/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![FastMCP 4](https://img.shields.io/badge/FastMCP-4.2%2B-0f172a)](https://gofastmcp.com/)
<!-- Uncomment once published on PyPI:
[![PyPI version](https://img.shields.io/pypi/v/scoutstack.svg)](https://pypi.org/project/scoutstack/)
-->
<!-- Uncomment once your Buy Me a Coffee page is live:
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/YOUR_HANDLE)
-->

> **Project-aware open-source tool discovery, compatibility radar, and interactive stack/workflow architect for coding agents.**
>
> **Context7** teaches your agent how to use a library after you pick it. **ScoutStack** helps your agent discover, verify, and choose the right modern, *project-compatible* open-source tools, workflows, and MCP integrations *before* writing code.

Built with **Python**, **FastMCP 4.2+** (*Skills over MCP* + *MCP 2.0 Background Tasks*), and distributed for local **zero-API-key** execution via **`uvx`**.

---

## Quick Start (Zero API Key)

### Option A — Let Your AI Agent Install It For You (Fastest)
Paste this prompt into **Antigravity**, **Claude Code**, **Cursor**, or **Codex**:

```text
Configure the ScoutStack MCP server (`uvx --from git+https://github.com/PetronioValentini/scoutstack scoutstack`) in my MCP settings, run `uvx --from git+https://github.com/PetronioValentini/scoutstack scoutstack install-skills --target all` to install its Agent Skills, and run `scoutstack doctor` to verify my machine profile.
```

### Option B — One-Line CLI Setup

```bash
# 1. Verify your machine profile (RAM, GPU/VRAM, CUDA, workspace stack)
uvx --from git+https://github.com/PetronioValentini/scoutstack scoutstack doctor

# 2. Install both bundled Agent Skills (scoutstack-radar + scoutstack-architect)
uvx --from git+https://github.com/PetronioValentini/scoutstack scoutstack install-skills --target all
# Or via the Agent Skills CLI:
npx skills add PetronioValentini/scoutstack

# 3. Register MCP server in Claude Code (one-liner)
claude mcp add scoutstack -- uvx --from git+https://github.com/PetronioValentini/scoutstack scoutstack
```

### Option C — Manual MCP JSON Config (Cursor, Antigravity, Claude Desktop, Windsurf)

**From GitHub (available now):**

```json
{
  "mcpServers": {
    "scoutstack": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/PetronioValentini/scoutstack",
        "scoutstack"
      ]
    }
  }
}
```

**From PyPI (once published):**

```json
{
  "mcpServers": {
    "scoutstack": {
      "command": "uvx",
      "args": ["scoutstack"]
    }
  }
}
```

### Optional Gemini Upgrade (Pre-Digestion + Visual Benchmark Inspection)

`google-genai` is kept as an optional extra (`scoutstack[gemini]`) so default `uvx` startup stays lean:

```json
{
  "mcpServers": {
    "scoutstack": {
      "command": "uvx",
      "args": [
        "--with",
        "google-genai",
        "--from",
        "git+https://github.com/PetronioValentini/scoutstack",
        "scoutstack"
      ],
      "env": {
        "GEMINI_API_KEY": "your-gemini-api-key"
      }
    }
  }
}
```

### Optional Environment Variables

| Env Variable | Purpose |
| :--- | :--- |
| `GEMINI_API_KEY` | Enables structured transcript pre-digestion (JSON) + on-demand visual segment inspection (`inspect_video_segment`). Requires `--with google-genai` or `scoutstack[gemini]`. |
| `SCOUTSTACK_GEMINI_MODEL` | Override default Gemini model (default: `gemini-2.5-flash`). |
| `GITHUB_TOKEN` | Raises GitHub REST API rate limit from 60 req/h to 5,000 req/h. |
| `HF_TOKEN` | Authenticates Hugging Face Hub requests for higher limits or gated metadata. |
| `SCOUTSTACK_CACHE_DB` | Custom SQLite cache path (default: OS user cache directory). |

---

## Why ScoutStack?

Coding agents in the CLI face two blind spots:
1. **Stale training data:** Agents default to older libraries and miss breakthrough open-source tools released recently.
2. **Hype without technical verification:** A tool trending in demos might exceed your local GPU VRAM, carry a non-commercial/copyleft license, be archived, or conflict with your runtime version.

**ScoutStack** bridges the gap locally:
1. **Profiles your workspace & machine:** Inspects `pyproject.toml`, `package.json`, `Cargo.toml`, `go.mod`, `CMakeLists.txt`, `*.csproj`, `Dockerfile`, license, OS, system RAM, NVIDIA GPU/VRAM/CUDA (or Apple Silicon), and installed local CLIs.
2. **Scouts real-world demos on YouTube:** Two-phase `yt-dlp` discovery with Shorts/livestream filtering, query-aware anti-clickbait scoring, automatic GitHub/Hugging Face/arXiv/PyPI/npm link extraction, and parallel transcripts (`youtube-transcript-api` + `yt-dlp` fallback) cached in **SQLite WAL + FTS5**.
3. **Audits candidates objectively:** Verifies **GitHub**, **Hugging Face Hub** (including parameter-based FP16/4-bit VRAM estimation), and **Google `deps.dev`** against your local stack, license, and hardware — surfacing **3 execution tiers** (*Local OSS*, *Cloud GPU/Notebook*, or *Commercial API*).
4. **Discovers MCP integrations:** Queries the **Official MCP Registry** (`registry.modelcontextprotocol.io`) + GitHub to find verified MCP servers for your chosen tools.
5. **Ships two neutral Agent Skills (`SKILL.md`):** `scoutstack-radar` (focused tool discovery) and `scoutstack-architect` (progressive interactive stack, workflow & MCP design) — served natively via FastMCP 4.2 `SkillsDirectoryProvider` and installable via `scoutstack install-skills`.

---

## Example Output

**User prompt:** *"Find a modern open-source local 3D mesh generation tool compatible with my current Python project."*

1. `inspect_project_profile` detects: `Windows amd64 · 31.3 GB RAM · RTX 5070 (8.0 GB VRAM, CUDA 13.4) · Python >=3.11 · MIT`.
2. `search_youtube_radar` scans recent technical demos, filters Shorts & generic roundups, and extracts deduplicated GitHub/HF links.
3. `discover_and_audit_tools` audits candidates against the local profile and returns a grounded decision matrix:

```markdown
### Project Constraints Detected
Python >=3.11 | License: MIT | Windows amd64 | 31.3 GB RAM | RTX 5070 (8.0 GB VRAM, CUDA 13.4)

### Recommended for Your Project
- **ant-research/4DAnyone** (Apache-2.0, 1,602 stars, updated 11d ago) — Permissive license, active maintenance.
- **pypi:trimesh** (`v5.2.2`, MIT, updated 14d ago) — Pure Python mesh processing, matches runtime.

### Compatible with Caveats
- **visualbruno/3DGenStudio** (845 stars, `v4.2.3`) — Missing/unclear custom license; JavaScript primary language (requires CLI/API bridge).
- **Heavy 7B+ model weights** — FP16 (~15.4 GB VRAM) exceeds local 8.0 GB GPU; requires 4-bit quantization (~5.2 GB VRAM) or cloud GPU / commercial API fallback.
```

---

## MCP Tools, Resources & CLI Commands

| Capability | Type | Description |
| :--- | :--- | :--- |
| `inspect_project_profile` | MCP Tool | Extracts languages, runtime versions, package managers, dependencies, license, OS, RAM, GPU/VRAM, CUDA, and installed local CLIs. |
| `search_youtube_radar` | MCP Tool (`task=True`) | Two-phase zero-key `yt-dlp` discovery with Shorts/livestream filtering, query-aware anti-clickbait scoring, and deduplicated cross-creator repo/model links. |
| `get_transcripts` | MCP Tool (`task=True`) | Parallel transcript fetching (`youtube-transcript-api` + `yt-dlp` json3/vtt fallback) with SQLite WAL + FTS5 caching and optional Gemini structured JSON pre-digestion. |
| `discover_and_audit_tools` | MCP Tool (`task=True`) | Discovers and audits GitHub repos, Hugging Face models/Spaces (with parameter-based VRAM estimation), and PyPI/npm/Cargo/Go packages (`deps.dev`) with balanced source quotas, rate-limit `warnings`, and 3-tier `hardware_fit`. |
| `inspect_video_segment` | MCP Tool | Optional Gemini multimodal inspection of short video segments (`start_offset`/`end_offset` + `fps`, capped at 180s) for benchmark tables, code, or visual demos. |
| `discover_mcp_integrations` | MCP Tool | Searches the Official MCP Registry (`registry.modelcontextprotocol.io`) + GitHub to find verified MCP servers for any chosen tool/service. |
| `compose_architecture_blueprint` | MCP Tool | Read-only renderer producing a clean Markdown + Mermaid workflow blueprint and ready-to-paste `mcpServers` JSON snippet. |
| `search_cached_transcripts` | MCP Tool | Instant local SQLite FTS5 full-text search across previously fetched transcripts. |
| `scoutstack://status` | MCP Resource | Local cache stats and active optional upgrade flags (never exposes secrets). |
| `scoutstack-radar` | Agent Skill | Focused 4-phase workflow for single-capability tool discovery & compatibility auditing. |
| `scoutstack-architect` | Agent Skill | Domain-agnostic interactive Stack, Workflow & MCP Architect — progressive option-based questions, fast-track support, multi-step workflow proposals, 3-tier hardware fit, and opt-in MCP wiring. |
| `scoutstack doctor` | CLI Subcommand | Prints hardware, workspace profile, SQLite cache stats, bundled skills, and upgrade status (`--json` supported). |
| `scoutstack install-skills` | CLI Subcommand | Copies bundled `SKILL.md` files into `.agents/skills`, `.claude/skills`, `.cursor/skills` (`--target`, `--global`, `--dir`, `--force`). |

---

## Architecture

```text
skills/                         # Single source of truth for Skills (bundled into wheel by Hatchling)
├── scoutstack-radar/SKILL.md
└── scoutstack-architect/SKILL.md
src/scoutstack/
├── cli.py                      # `uvx scoutstack` (MCP STDIO/HTTP) + `doctor` + `install-skills`
├── server.py                   # Thin FastMCP 4.2 factory (Tools, TasksExtension, SkillsDirectoryProvider)
└── core/                       # 100% MCP-agnostic (reusable in CLI / FastAPI / remote workers)
    ├── config.py               # Zero-key defaults, safe env parsing, centralized USER_AGENT
    ├── http.py                 # Shared async HTTP GET with bounded exponential backoff retries
    ├── models.py               # Pydantic v2 domain schemas
    ├── cache.py                # SQLite WAL + FTS5 cache with deterministic closing & auto-pruning
    ├── project_profiler.py     # Local manifest (Py/JS/Rust/Go/C++/C#), license, RAM, GPU & CLI inspector
    ├── scoring.py              # URL extraction, anti-clickbait, license/runtime/VRAM compatibility engine
    ├── blueprint.py            # Markdown + Mermaid workflow & mcpServers JSON renderer
    ├── gemini.py               # Optional Gemini structured outputs + VideoMetadata inspection
    ├── radar.py                # High-level ScoutStackService orchestrator
    └── providers/
        ├── youtube.py          # Two-phase yt-dlp radar + youtube-transcript-api & yt-dlp subtitle fallback
        ├── github.py           # Parallel GitHub REST + language-targeted manifest & GPU README probing
        ├── huggingface.py      # Hugging Face Hub public API + parameter-based VRAM estimation
        ├── deps_dev.py         # Google deps.dev v3 public API
        └── mcp_registry.py     # Official MCP Registry + GitHub MCP server discovery
```

---

## Development & Demo Recording

```bash
# Sync dependencies (including dev tools & optional gemini extra)
uv sync --extra gemini

# Run lint, static type check, and full test suite
uv run ruff check .
uv run mypy
uv run pytest -v

# Build wheel & test CLI utilities
uv build --wheel
uv run scoutstack doctor
```

To regenerate a crisp terminal demo GIF using [Charmbracelet VHS](https://github.com/charmbracelet/vhs):

```bash
vhs assets/demo.tape
```

---

## Contributing, Security & Support

- **Contributing:** See [CONTRIBUTING.md](CONTRIBUTING.md) for dev setup, quality gates, and anti-anchoring guidelines.
- **Security:** See [SECURITY.md](SECURITY.md) for our threat model and vulnerability disclosure policy.
- **Changelog:** See [CHANGELOG.md](CHANGELOG.md).
- **Support ScoutStack:** If ScoutStack saves you hours of research, starring the repository helps others discover it!
<!-- Uncomment once your Buy Me a Coffee page is live:
  You can also support ongoing maintenance via [Buy Me a Coffee](https://buymeacoffee.com/YOUR_HANDLE).
-->

## License

MIT — see [LICENSE](LICENSE).
