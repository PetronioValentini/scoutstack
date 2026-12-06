# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in **ScoutStack**, please do **not** open a public issue.
Instead, report it privately via GitHub Security Advisories:

- https://github.com/PetronioValentini/scoutstack/security/advisories/new

Include reproduction steps, affected version, and impact if known. We will acknowledge reports promptly and coordinate a fix before disclosure.

## Security Design & Threat Model

ScoutStack is a local-first MCP server that ingests untrusted third-party data (YouTube titles, descriptions, transcripts, GitHub/Hugging Face metadata, and MCP Registry listings). To minimize risk:

1. **Read-Only MCP Tool Surface:** MCP tools exposed over FastMCP do not write arbitrary files to disk or install binaries/packages automatically. `compose_architecture_blueprint` returns Markdown + JSON only; any file writes or tool installations remain under the host client's permission model and require explicit user consent.
2. **Untrusted Data Delimitation:** Optional Gemini transcript pre-digestion wraps third-party transcripts inside `<untrusted_transcript>...</untrusted_transcript>` tags (with closing tags escaped) and instructs the model to treat transcripts strictly as data.
3. **No Secret Exposure & Zero Telemetry:** Optional API keys (`GEMINI_API_KEY`, `GITHUB_TOKEN`, `HF_TOKEN`) are read exclusively from environment variables, never logged, never stored in SQLite, and never exposed in `scoutstack://status` or `scoutstack doctor`.
4. **Local Cache Hygiene:** Cached metadata and transcripts live in a local SQLite WAL database under the OS user cache directory with automatic TTL expiration pruning.
