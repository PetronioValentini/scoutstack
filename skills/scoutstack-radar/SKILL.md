---
name: scoutstack-radar
description: Focused single-capability discovery & compatibility audit for modern open-source libraries, tools, and AI models against the user's current project (stack, runtime, hardware, and license). Use when the user wants to find or compare tools for a specific feature or component; for full multi-layer project architecture and interactive stack/workflow design, use `scoutstack-architect` instead.
---

# ScoutStack Radar — Project-Aware Tool Discovery Workflow

Follow this 4-phase protocol so you never rely on outdated model knowledge, never fall for clickbait, and never recommend tools that conflict with the user's stack, hardware, or license.

## Phase 1: Profile the Local Project & Check Local Cache
1. Call `inspect_project_profile(project_path=".")` (or the target workspace path) first.
2. Note hard constraints:
   - Primary languages & runtime constraints (e.g. Python, Node, Rust, Go, C++, C#)
   - Existing dependencies and package manager
   - Project license (flag copyleft or non-commercial conflicts against permissive projects)
   - Hardware constraints (OS, RAM GB, Apple Silicon vs. NVIDIA GPU & VRAM GB, CUDA)
3. Optionally call `search_cached_transcripts(query=...)` to reuse any matching insights already indexed in the local SQLite FTS5 cache at zero network cost.

## Phase 2: Sequential Multi-Source Discovery (YouTube -> Repository & Model Audit)
1. **Step 1 — Scout Recent Demos:** Call `search_youtube_radar(query=..., max_results=12, window_days=180, sort_by="signal_score")`.
   - Prioritize videos with high `signal_score` and extracted repository/model/paper links.
   - Discard low-signal hype videos lacking technical references.
2. **Step 2 — Objective Verification:** After Step 1 completes, call `discover_and_audit_tools(...)` passing:
   - `query`: concise technical keywords (for direct GitHub / Hugging Face discovery alongside YouTube links)
   - `github_repos`: top deduplicated GitHub repos from `search_youtube_radar.top_links`
   - `hf_models`: any Hugging Face models/spaces from `top_links` (set `include_hf_search=True` for AI/ML/media tasks)
   - `packages`: any `<ecosystem>:<package>` links found
   - `video_mentions`: map of `canonical_id -> source_video_ids` so cross-creator consensus boosts ranking
   - `project_path`: `"."` so runtime, license, and hardware compatibility are scored automatically

## Phase 3: Deep Verification (Transcripts + Surgical Visual Inspection)
1. Select the top **4 to 8 highest-signal videos** (especially those citing multiple candidate repos or running benchmarks).
2. Call `get_transcripts(video_ids_or_urls=[...], topic_context=..., use_gemini_digest=True)`.
   - If Gemini pre-digestion is active, read the structured `digest` (tools, pricing, pros/cons, hardware notes, workflows, `clickbait_verdict`, and `visual_cues`).
   - If running in zero-key mode (or if `digest_warning` appears), pass `keyword_filter` (e.g. `"benchmark vram license install latency"`) to keep context tight.
3. **Only when needed** (e.g. a `visual_cue` flags a benchmark chart, diagram, or visual quality comparison not read aloud), call `inspect_video_segment(video_id_or_url=..., start_seconds=..., end_seconds=..., question=...)` on short windows (15–60 seconds). Never send entire videos.

## Phase 4: Deliver the Decision Matrix
Synthesize cross-creator consensus + objective repository audits into four sections:

1. **Project Constraints Detected** — 1-line summary of stack, runtime, license, RAM, and GPU/VRAM.
2. **Recommended for Your Project** — Top 1–3 candidates (`status == "recommended"`), explaining *why* they win, verified license, last update/release, `hardware_fit` / `recommended_tier`, install hint, and clickable video proof links (`[MM:SS](https://www.youtube.com/watch?v=...&t=...s)`).
3. **Compatible with Caveats** — Strong modern alternatives with trade-offs (e.g. tight VRAM -> suggest `cloud_or_api_fallback`, copyleft license, language bridge needed).
4. **Filtered Out / Discarded** — Hyped or outdated options explicitly rejected (archived repo, non-commercial license, hardware blocker, or clickbait without repo backing).

## Graceful Degradation & Grounding Rules
- **If `search_youtube_radar` fails or returns 0 videos:** do NOT retry in a loop — proceed directly with `discover_and_audit_tools(query=..., include_github_search=True, ...)` and tell the user YouTube discovery was skipped.
- **If `warnings` reports a rate limit (e.g. HTTP 403/429 on GitHub):** surface the warning clearly to the user (mentioning `GITHUB_TOKEN` / `HF_TOKEN`) and deliver the best report possible from available sources and cache.
- Never fabricate repository stats, licenses, or timestamps; cite only fields returned by ScoutStack tools.
- Prefer current, non-deprecated releases (`latest_release` verified live) and flag deprecated runtimes, libraries, or CI actions to be upgraded at the root rather than silencing warnings.
- If a candidate is missing license info, explicitly flag it as a manual check before production use.
