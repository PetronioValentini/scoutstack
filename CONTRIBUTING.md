# Contributing to ScoutStack

Thank you for helping improve **ScoutStack**!

## Development Setup

ScoutStack uses [`uv`](https://docs.astral.sh/uv/) and Python `>=3.11`:

```bash
git clone https://github.com/PetronioValentini/scoutstack.git
cd scoutstack
uv sync --extra gemini
```

## Quality Checks

Before opening a pull request, make sure all checks pass cleanly:

```bash
uv run ruff check .
uv run mypy
uv run pytest -v
uv build --wheel
```

## Core Design Principles

1. **Zero API Keys by Default:** Core discovery, profiling, caching, and auditing must work out of the box without mandatory API keys. Paid/keyed services must degrade gracefully as optional upgrades.
2. **Keep `core/` Framework-Agnostic:** Business logic in `src/scoutstack/core/` should never import FastMCP so it remains reusable across STDIO MCP, CLI, and future HTTP/API frontends.
3. **Zero Anchoring Bias in Skills & Prompts:** Do **not** hardcode specific commercial tools, engines, or framework names as examples inside `skills/*/SKILL.md` or `core/scoring.py`. Keep prompts domain-agnostic so recommendations always come from live tool data (`tests/test_skills_integrity.py` enforces this in CI).
4. **Never Silence Deprecation Warnings:** Upgrade outdated dependencies, runtimes, or CI actions at the root rather than suppressing warnings.
5. **Read-Only MCP Surface & Explicit Consent:** MCP tools must not silently write arbitrary files or install binaries/servers without user approval.
