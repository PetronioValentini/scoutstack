"""Technical URL extraction, anti-clickbait scoring, and project compatibility checks."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import urlparse

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from scoutstack.core.models import (
    CompatibilityCheck,
    CompatibilityStatus,
    ExecutionTier,
    ExtractedLink,
    HardwareFit,
    LinkKind,
    ProjectProfile,
    ToolCandidateAudit,
)

_URL_RE = re.compile(r"https?://[^\s<>()\[\]\"'`]+", re.IGNORECASE)

_IGNORED_DOMAINS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "twitter.com",
    "x.com",
    "instagram.com",
    "www.instagram.com",
    "tiktok.com",
    "www.tiktok.com",
    "facebook.com",
    "www.facebook.com",
    "linkedin.com",
    "www.linkedin.com",
    "discord.gg",
    "discord.com",
    "patreon.com",
    "www.patreon.com",
    "buymeacoffee.com",
    "ko-fi.com",
    "linktr.ee",
    "amzn.to",
    "bit.ly",
    "t.co",
    "twitch.tv",
    "www.twitch.tv",
    "reddit.com",
    "www.reddit.com",
}

_GITHUB_NON_REPOS = {
    "topics",
    "explore",
    "trending",
    "marketplace",
    "sponsors",
    "settings",
    "notifications",
    "issues",
    "pulls",
    "orgs",
    "users",
    "features",
    "pricing",
    "about",
    "login",
    "signup",
}

_CLICKBAIT_PATTERNS = [
    re.compile(
        r"\b(insane|unbelievable|mind[- ]?blowing|game\s*over|destroys|kills|dead|rip)\b", re.I
    ),
    re.compile(
        r"\b(100x|1000x|secret|shocking|never\s+use|stop\s+using|you\s+won'?t\s+believe)\b", re.I
    ),
    re.compile(r"[!?]{2,}"),
]

_TECH_SIGNAL_PATTERNS = [
    re.compile(
        r"\b(benchmark|benchmarks|open[- ]?source|github|hugging\s*face|vram|gpu|cuda|local|install|setup|comparison|vs\.?|architecture|weights|apache|mit)\b",
        re.I,
    ),
]

_CHAPTER_RE = re.compile(r"(?:^|\n)\s*\d{1,2}:\d{2}(?::\d{2})?\s+\S+", re.MULTILINE)

_QUERY_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "best",
    "top",
    "new",
    "free",
    "open",
    "source",
    "opensource",
    "local",
    "github",
    "tool",
    "tools",
    "app",
    "apps",
    "how",
    "use",
    "using",
    "tutorial",
    "review",
    "comparison",
}

_PERMISSIVE_LICENSES = {
    "MIT",
    "APACHE-2.0",
    "APACHE 2.0",
    "BSD-2-CLAUSE",
    "BSD-3-CLAUSE",
    "ISC",
    "UNLICENSE",
    "0BSD",
    "CC0-1.0",
    "MPL-2.0",
    "ZLIB",
    "BSL-1.0",
}

_STRONG_COPYLEFT_PREFIXES = ("AGPL", "GPL")
_UNCLEAR_LICENSES = {"", "NOASSERTION", "OTHER", "UNKNOWN", "NONE"}
_NON_COMMERCIAL_RE = re.compile(
    r"(?:^|[^a-z0-9])(nc|cc-by-nc(?:-[a-z0-9.]+)?|non[- ]?commercial|noncommercial|proprietary)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)
_LICENSE_SPLIT_RE = re.compile(r"\s*(?:,|;|\bOR\b|\bAND\b|/)\s*", re.IGNORECASE)


def build_timestamp_url(video_id: str, seconds: float) -> str:
    """Build a clickable YouTube URL pointing to an exact second."""
    return f"https://www.youtube.com/watch?v={video_id}&t={max(0, int(seconds))}s"


def classify_and_canonicalize_url(raw_url: str) -> tuple[LinkKind, str, str] | None:
    """Classify a technical URL and return (kind, canonical_id, cleaned_url) or None if ignored."""
    cleaned = raw_url.rstrip(".,;:!?)'\"]}>")
    parsed = urlparse(cleaned)
    host = parsed.netloc.lower()
    if not host or host in _IGNORED_DOMAINS:
        return None
    bare_host = host[4:] if host.startswith("www.") else host
    if bare_host in _IGNORED_DOMAINS:
        return None

    segments = [seg for seg in parsed.path.split("/") if seg]

    # GitHub repository
    if bare_host == "github.com":
        if len(segments) >= 2 and segments[0].lower() not in _GITHUB_NON_REPOS:
            owner = segments[0]
            repo = segments[1].removesuffix(".git")
            canonical = f"{owner}/{repo}"
            return ("github", canonical, f"https://github.com/{canonical}")
        return None

    # Hugging Face model / space / dataset
    if bare_host in {"huggingface.co", "hf.co"}:
        if len(segments) >= 3 and segments[0] in {"spaces", "datasets"}:
            canonical = f"{segments[0]}/{segments[1]}/{segments[2]}"
            return ("huggingface", canonical, f"https://huggingface.co/{canonical}")
        if len(segments) >= 2 and segments[0] not in {
            "docs",
            "blog",
            "papers",
            "models",
            "collections",
            "spaces",
            "datasets",
            "tasks",
        }:
            canonical = f"{segments[0]}/{segments[1]}"
            return ("huggingface", canonical, f"https://huggingface.co/{canonical}")
        return None

    # arXiv paper
    if bare_host == "arxiv.org" and len(segments) >= 2 and segments[0] in {"abs", "pdf"}:
        paper_id = segments[1].removesuffix(".pdf")
        return ("arxiv", paper_id, f"https://arxiv.org/abs/{paper_id}")

    # PyPI package
    if bare_host == "pypi.org" and len(segments) >= 2 and segments[0] == "project":
        pkg = segments[1].lower()
        return ("pypi", pkg, f"https://pypi.org/project/{pkg}/")

    # npm package
    if bare_host == "npmjs.com" and len(segments) >= 2 and segments[0] == "package":
        pkg = (
            "/".join(segments[1:3])
            if segments[1].startswith("@") and len(segments) >= 3
            else segments[1]
        )
        return ("npm", pkg.lower(), f"https://www.npmjs.com/package/{pkg}")

    # Documentation sites
    if (
        bare_host.startswith("docs.")
        or bare_host.endswith(".readthedocs.io")
        or "docs" in segments[:2]
    ):
        canonical = f"{bare_host}/{'/'.join(segments[:2])}".rstrip("/")
        return ("docs", canonical, cleaned)

    return None


def extract_links_from_text(text: str, video_id: str | None = None) -> list[ExtractedLink]:
    """Extract and deduplicate technical URLs from a video description or text block."""
    seen: dict[tuple[LinkKind, str], ExtractedLink] = {}
    for match in _URL_RE.findall(text or ""):
        classified = classify_and_canonicalize_url(match)
        if not classified:
            continue
        kind, canonical_id, cleaned_url = classified
        key = (kind, canonical_id.lower())
        if key not in seen:
            seen[key] = ExtractedLink(
                url=cleaned_url,
                kind=kind,
                canonical_id=canonical_id,
                mention_count=1,
                source_video_ids=[video_id] if video_id else [],
            )
    return list(seen.values())


def aggregate_links(video_links: list[list[ExtractedLink]]) -> list[ExtractedLink]:
    """Deduplicate extracted links across multiple videos and sort by cross-creator mentions."""
    merged: dict[tuple[LinkKind, str], ExtractedLink] = {}
    for links in video_links:
        for link in links:
            key = (link.kind, link.canonical_id.lower())
            if key not in merged:
                merged[key] = ExtractedLink(
                    url=link.url,
                    kind=link.kind,
                    canonical_id=link.canonical_id,
                    mention_count=len(set(link.source_video_ids)) or link.mention_count,
                    source_video_ids=list(dict.fromkeys(link.source_video_ids)),
                )
            else:
                existing = merged[key]
                added_new_video = False
                for vid in link.source_video_ids:
                    if vid not in existing.source_video_ids:
                        existing.source_video_ids.append(vid)
                        added_new_video = True
                if existing.source_video_ids:
                    existing.mention_count = len(existing.source_video_ids)
                elif not link.source_video_ids or added_new_video:
                    existing.mention_count += 1

    kind_priority = {
        "github": 0,
        "huggingface": 1,
        "pypi": 2,
        "npm": 3,
        "arxiv": 4,
        "docs": 5,
        "other": 6,
    }
    return sorted(
        merged.values(),
        key=lambda item: (
            -item.mention_count,
            kind_priority.get(item.kind, 9),
            item.canonical_id.lower(),
        ),
    )


def _extract_topic_terms(query: str | None) -> list[str]:
    if not query:
        return []
    tokens = re.findall(r"[a-z0-9][a-z0-9.+-]*", query.lower())
    return list(
        dict.fromkeys(tok for tok in tokens if len(tok) >= 2 and tok not in _QUERY_STOPWORDS)
    )


def _term_in_text(term: str, lower_text: str) -> bool:
    """Match query terms with alphanumeric boundaries to prevent false hits on short tokens."""
    return bool(re.search(rf"(?:^|[^a-z0-9]){re.escape(term)}(?:$|[^a-z0-9])", lower_text))


def score_video_signal(
    *,
    title: str,
    description: str,
    extracted_links: list[ExtractedLink],
    duration_seconds: int | None,
    view_count: int | None,
    like_count: int | None,
    query: str | None = None,
) -> tuple[float, list[str]]:
    """Compute a 0-100 anti-clickbait technical signal score with explainable reasons."""
    score = 45.0
    reasons: list[str] = []

    high_value_links = [
        lnk
        for lnk in extracted_links
        if lnk.kind in {"github", "huggingface", "arxiv", "pypi", "npm"}
    ]
    if high_value_links:
        bonus = min(22.0, 12.0 + 5.0 * (len(high_value_links) - 1))
        score += bonus
        reasons.append(
            f"+{bonus:.0f}: {len(high_value_links)} technical repo/model/paper link(s) in description"
        )
    elif any(lnk.kind == "docs" for lnk in extracted_links):
        score += 8.0
        reasons.append("+8: official documentation link in description")
    else:
        score -= 12.0
        reasons.append("-12: no technical repository/model links in description")

    # Topic relevance against user query (keeps focused deep-dives above generic news roundups)
    topic_terms = _extract_topic_terms(query)
    if topic_terms:
        title_lower = (title or "").lower()
        desc_head = (description or "")[:900].lower()
        title_hits = sum(1 for t in topic_terms if _term_in_text(t, title_lower))
        desc_hits = sum(1 for t in topic_terms if _term_in_text(t, desc_head))
        title_ratio = title_hits / len(topic_terms)
        if title_ratio >= 0.5:
            score += 12.0
            reasons.append(
                f"+12: strong topic match in title ({title_hits}/{len(topic_terms)} terms)"
            )
        elif title_hits > 0:
            score += 5.0
            reasons.append(
                f"+5: partial topic match in title ({title_hits}/{len(topic_terms)} terms)"
            )
        elif desc_hits == 0:
            score -= 22.0
            reasons.append("-22: off-topic (no query terms matched in title or description)")
        else:
            score -= 14.0
            reasons.append("-14: generic roundup/indirect match (no query terms in title)")

        if len(high_value_links) > 10 and title_hits == 0:
            score -= 10.0
            reasons.append("-10: broad multi-tool roundup link dump")

    # Chapters indicate structured walkthroughs/benchmarks
    if len(_CHAPTER_RE.findall(description or "")) >= 3:
        score += 10.0
        reasons.append("+10: structured chapter timestamps")

    # Technical terminology in title/description
    combined = f"{title}\n{description[:600]}"
    if any(pat.search(combined) for pat in _TECH_SIGNAL_PATTERNS):
        score += 8.0
        reasons.append("+8: technical/benchmark terminology")

    # Sweet spot duration (4 to 45 minutes)
    if duration_seconds is not None:
        if 240 <= duration_seconds <= 2700:
            score += 6.0
            reasons.append("+6: technical deep-dive duration (4-45 min)")
        elif duration_seconds < 120:
            score -= 15.0
            reasons.append("-15: very short clip (<2 min)")

    # Engagement ratio (likes / views)
    if view_count and like_count and view_count >= 500:
        ratio = like_count / view_count
        if ratio >= 0.035:
            score += 8.0
            reasons.append(f"+8: strong like/view ratio ({ratio:.1%})")
        elif ratio < 0.01:
            score -= 8.0
            reasons.append(f"-8: low like/view ratio ({ratio:.1%})")

    # Clickbait detection
    clickbait_hits = sum(1 for pat in _CLICKBAIT_PATTERNS if pat.search(title or ""))
    words = [w for w in re.findall(r"[A-Za-z]{3,}", title or "")]
    caps_ratio = (sum(1 for w in words if w.isupper()) / len(words)) if words else 0.0

    if clickbait_hits > 0:
        penalty = min(24.0, 10.0 * clickbait_hits)
        if not high_value_links:
            penalty += 10.0
        score -= penalty
        reasons.append(f"-{penalty:.0f}: hype/clickbait phrasing in title")
    if caps_ratio >= 0.45 and len(words) >= 4:
        score -= 10.0
        reasons.append("-10: excessive ALL-CAPS title")

    clamped = round(max(0.0, min(100.0, score)), 1)
    return clamped, reasons


def _parse_iso_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        cleaned = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _parse_license_parts(raw_license: str | None) -> list[str]:
    if not raw_license:
        return []
    parts = [p.strip("() \t\n\r").upper() for p in _LICENSE_SPLIT_RE.split(raw_license)]
    return [p for p in parts if p]


def _check_python_compat(
    project_spec: str | None, tool_reqs: list[str]
) -> tuple[bool | None, str | None]:
    """Check if the project's Python version/specifier overlaps with a tool's requires-python."""
    if not project_spec:
        return None, None
    tool_py = next((r for r in tool_reqs if r.lower().startswith("python:")), None)
    if not tool_py:
        return None, None

    tool_spec_str = tool_py.split(":", 1)[-1].strip()
    if not tool_spec_str:
        return None, None
    try:
        tool_spec = SpecifierSet(tool_spec_str)
    except InvalidSpecifier:
        return None, None

    # Concrete detected version (e.g. "detected:3.12.10")
    if project_spec.startswith("detected:"):
        ver_str = project_spec.split(":", 1)[-1].strip()
        try:
            proj_ver = Version(ver_str)
        except InvalidVersion:
            return None, None
        if proj_ver in tool_spec:
            return True, f"Detected Python {proj_ver} satisfies {tool_spec_str}"
        return (
            False,
            f"Detected Python {proj_ver} conflicts with tool requirement ({tool_spec_str})",
        )

    # Project declares a specifier range (e.g. ">=3.9" or ">=3.11,<3.13")
    try:
        proj_spec = SpecifierSet(project_spec.strip())
    except InvalidSpecifier:
        ver_match = re.search(r"(\d+\.\d+(?:\.\d+)?)", project_spec)
        if not ver_match:
            return None, None
        try:
            proj_ver = Version(ver_match.group(1))
        except InvalidVersion:
            return None, None
        if proj_ver in tool_spec:
            return True, f"Python {proj_ver} satisfies {tool_spec_str}"
        return (
            False,
            f"Project Python ({project_spec}) may conflict with tool requirement ({tool_spec_str})",
        )

    probe_versions = [
        Version(f"3.{minor}.{patch}") for minor in range(8, 18) for patch in (0, 5, 10, 99)
    ]
    compatible_versions = [v for v in probe_versions if v in proj_spec and v in tool_spec]
    if compatible_versions:
        return (
            True,
            f"Python spec ({project_spec}) overlaps with tool requirement ({tool_spec_str})",
        )
    return (
        False,
        f"Project Python range ({project_spec}) does not overlap with tool requirement ({tool_spec_str})",
    )


_NODE_HYPHEN_RE = re.compile(r"(\d+)(?:\.\d+)*\s+-\s+(\d+)(?:\.\d+)*")


def _node_major_satisfies(spec: str, major: int) -> bool:
    """Evaluate Node.js engine major version bounds (e.g. '>=18 <22', '18 - 22', '^20', '!=19')."""
    normalized = _NODE_HYPHEN_RE.sub(lambda m: f">={m.group(1)} <={m.group(2)}", spec)
    clauses = re.findall(r"(>=|<=|!=|>|<|\^|~|=)?\s*(\d+)(?:\.\d+)*", normalized)
    if not clauses:
        return True
    for op, num_str in clauses:
        bound = int(num_str)
        if op == ">=" and not (major >= bound):
            return False
        if op == ">" and not (major > bound):
            return False
        if op == "<=" and not (major <= bound):
            return False
        if op == "<" and not (major < bound):
            return False
        if op == "!=" and major == bound:
            return False
        if op in {"^", "~", "=", ""} and major != bound:
            return False
    return True


def _check_node_compat(
    project_spec: str | None, tool_reqs: list[str]
) -> tuple[bool | None, str | None]:
    """Check whether project and tool Node.js major version ranges overlap."""
    if not project_spec:
        return None, None
    tool_node = next((r for r in tool_reqs if r.lower().startswith("node:")), None)
    if not tool_node:
        return None, None
    tool_str = tool_node.split(":", 1)[-1].strip()
    if not tool_str:
        return None, None

    # Handle OR branches (||) cleanly
    proj_branches = [b.strip() for b in project_spec.split("||") if b.strip()]
    tool_branches = [b.strip() for b in tool_str.split("||") if b.strip()]
    probe_majors = range(14, 29)
    overlap = [
        m
        for m in probe_majors
        if any(_node_major_satisfies(pb, m) for pb in proj_branches)
        and any(_node_major_satisfies(tb, m) for tb in tool_branches)
    ]
    if overlap:
        return True, f"Node range ({project_spec}) overlaps with tool requirement ({tool_str})"
    return (
        False,
        f"Project Node range ({project_spec}) does not overlap with tool requirement ({tool_str})",
    )


def _extract_vram_requirements(hardware_notes: list[str]) -> tuple[float | None, float | None]:
    """Extract (primary_vram_gb, quantized_vram_gb) from hardware notes."""
    primary_vram: float | None = None
    quantized_vram: float | None = None
    vram_re = re.compile(r"~?(\d+(?:\.\d+)?)\s*gb\s*(?:vram|gpu)", re.I)

    for note in hardware_notes:
        lower = note.lower()
        matches = [float(m.group(1)) for m in vram_re.finditer(note)]
        if not matches:
            continue
        if "if 4-bit quantized" in lower and len(matches) >= 2:
            # Format: "estimated ~15.4 GB VRAM (FP16) or ~5.2 GB VRAM if 4-bit quantized"
            fp16, q4 = matches[0], matches[1]
            primary_vram = fp16 if primary_vram is None else min(primary_vram, fp16)
            quantized_vram = q4 if quantized_vram is None else min(quantized_vram, q4)
        else:
            val = matches[0]
            primary_vram = val if primary_vram is None else min(primary_vram, val)
    return primary_vram, quantized_vram


def evaluate_compatibility(
    audit: ToolCandidateAudit,
    profile: ProjectProfile | None = None,
) -> CompatibilityCheck:
    """Evaluate an audited tool/model against health standards and an optional ProjectProfile."""
    score = 65.0
    reasons: list[str] = []
    caveats: list[str] = []
    blockers: list[str] = []
    hardware_fit: HardwareFit = "not_applicable"
    recommended_tier: ExecutionTier = "local_oss"
    cloud_or_api_fallback: str | None = None

    # 1. Maintenance & Archived status
    if audit.archived:
        score -= 45.0
        blockers.append("Repository is archived (unmaintained).")

    updated_dt = _parse_iso_date(audit.last_updated)
    if updated_dt is not None:
        age_days = (datetime.now(UTC) - updated_dt).days
        if age_days <= 90:
            score += 12.0
            reasons.append(f"Actively maintained (updated {age_days}d ago).")
        elif age_days <= 365:
            score += 4.0
            reasons.append(f"Maintained within the past year ({age_days}d ago).")
        elif age_days <= 540:
            score -= 10.0
            caveats.append(f"No updates for ~{age_days // 30} months.")
        else:
            score -= 25.0
            caveats.append(f"Potentially stale: last updated ~{age_days // 30} months ago.")

    # 2. Community traction & cross-video consensus
    if audit.stars_or_likes is not None:
        if audit.stars_or_likes >= 1000:
            score += 10.0
            reasons.append(f"Strong community adoption ({audit.stars_or_likes:,} stars/likes).")
        elif audit.stars_or_likes >= 100:
            score += 5.0
            reasons.append(f"Growing adoption ({audit.stars_or_likes:,} stars/likes).")

    if len(audit.mentioned_in_videos) >= 2:
        score += 10.0
        reasons.append(
            f"Cross-creator consensus: cited in {len(audit.mentioned_in_videos)} videos."
        )

    # 3. License compatibility (supports single, dual, and SPDX expressions)
    raw_lic = (audit.license_spdx or "").strip()
    lic_upper = raw_lic.upper()
    lic_parts = _parse_license_parts(raw_lic)
    proj_lic_parts = _parse_license_parts(profile.project_license if profile else None)
    proj_is_permissive = bool(proj_lic_parts) and any(
        p in _PERMISSIVE_LICENSES for p in proj_lic_parts
    )

    if (
        not lic_parts
        or lic_upper in _UNCLEAR_LICENSES
        or all(p in _UNCLEAR_LICENSES for p in lic_parts)
    ):
        score -= 8.0
        caveats.append("License is missing or unclear; verify manually before production use.")
    elif _NON_COMMERCIAL_RE.search(raw_lic):
        score -= 25.0
        caveats.append(f"Restrictive/non-commercial license ({audit.license_spdx}).")
    elif any(p in _PERMISSIVE_LICENSES for p in lic_parts) and not (
        " AND " in lic_upper and any(p.startswith(_STRONG_COPYLEFT_PREFIXES) for p in lic_parts)
    ):
        score += 8.0
        reasons.append(f"Permissive license ({audit.license_spdx}).")
    elif any(p.startswith(_STRONG_COPYLEFT_PREFIXES) for p in lic_parts):
        if proj_is_permissive:
            score -= 25.0
            blockers.append(
                f"Copyleft license ({audit.license_spdx}) conflicts with permissive project license ({profile.project_license if profile else ''})."
            )
        else:
            score -= 10.0
            caveats.append(
                f"Strong copyleft license ({audit.license_spdx}); check distribution obligations."
            )

    # 4. Project-aware stack & hardware matching
    if profile is not None:
        proj_langs = {lang.lower() for lang in profile.languages}
        tool_lang = (audit.primary_language or "").lower()
        if proj_langs and tool_lang:
            js_ts = {"javascript", "typescript"}
            if tool_lang in proj_langs or (tool_lang in js_ts and proj_langs & js_ts):
                score += 10.0
                reasons.append(f"Matches project language ({audit.primary_language}).")
            elif audit.source == "github":
                score -= 5.0
                caveats.append(
                    f"Primary language is {audit.primary_language}, while project uses {', '.join(profile.languages)} (may require CLI/API bridge)."
                )

        # Python & Node runtime specifier checks
        py_ok, py_msg = _check_python_compat(
            profile.runtime_versions.get("python"),
            audit.runtime_requirements,
        )
        if py_ok is True and py_msg:
            score += 5.0
            reasons.append(py_msg)
        elif py_ok is False and py_msg:
            score -= 20.0
            blockers.append(py_msg)

        node_ok, node_msg = _check_node_compat(
            profile.runtime_versions.get("node"),
            audit.runtime_requirements,
        )
        if node_ok is True and node_msg:
            score += 5.0
            reasons.append(node_msg)
        elif node_ok is False and node_msg:
            score -= 20.0
            blockers.append(node_msg)

        # Hardware / VRAM check with neutral multi-tier fallback guidance
        parsed_min, parsed_q4 = _extract_vram_requirements(audit.hardware_notes)
        min_vram = audit.estimated_vram_gb if audit.estimated_vram_gb is not None else parsed_min
        q4_vram = audit.quantized_vram_gb if audit.quantized_vram_gb is not None else parsed_q4

        effective_vram_gb = profile.hardware.vram_gb
        memory_label = "local GPU VRAM"
        if (
            effective_vram_gb is None
            and profile.hardware.is_apple_silicon
            and profile.hardware.ram_gb is not None
        ):
            effective_vram_gb = round(profile.hardware.ram_gb * 0.70, 1)
            memory_label = (
                f"Apple Silicon unified memory budget (~{effective_vram_gb} GB of "
                f"{profile.hardware.ram_gb} GB RAM)"
            )

        if min_vram is not None:
            if effective_vram_gb is not None:
                if effective_vram_gb >= min_vram * 1.25:
                    hardware_fit = "fits_local"
                    score += 5.0
                    reasons.append(
                        f"Fits {memory_label} comfortably ({effective_vram_gb} GB >= {min_vram:g} GB required)."
                    )
                elif effective_vram_gb >= min_vram:
                    hardware_fit = "tight_local"
                    score += 2.0
                    reasons.append(
                        f"Fits {memory_label} ({effective_vram_gb} GB >= {min_vram:g} GB required)."
                    )
                    caveats.append(
                        "Memory headroom is tight; consider quantized weights (FP8/INT4/GGUF) or a cloud GPU / cloud notebook for larger batches."
                    )
                elif q4_vram is not None and effective_vram_gb >= q4_vram:
                    hardware_fit = "tight_local"
                    recommended_tier = "hybrid"
                    cloud_or_api_fallback = (
                        f"FP16 weights (~{min_vram:g} GB VRAM) exceed {memory_label} ({effective_vram_gb} GB), "
                        f"but 4-bit quantized weights (~{q4_vram:g} GB VRAM) can fit locally; otherwise use a cloud GPU / cloud notebook or hosted API."
                    )
                    caveats.append(
                        f"Requires 4-bit quantization (~{q4_vram:g} GB VRAM) to fit {memory_label} ({effective_vram_gb} GB); full FP16 (~{min_vram:g} GB VRAM) will not fit."
                    )
                else:
                    hardware_fit = "needs_cloud_or_api"
                    recommended_tier = "cloud_notebook_oss"
                    cloud_or_api_fallback = (
                        f"Requires ~{min_vram:g} GB VRAM ({memory_label}: {effective_vram_gb} GB). "
                        "Run open-source weights on a cloud GPU / cloud notebook, or use a hosted/commercial API."
                    )
                    score -= 25.0
                    blockers.append(
                        f"Requires ~{min_vram:g} GB VRAM, but {memory_label} is {effective_vram_gb} GB ({profile.hardware.gpu_name})."
                    )
            else:
                hardware_fit = "needs_cloud_or_api"
                recommended_tier = "cloud_notebook_oss"
                cloud_or_api_fallback = (
                    f"Requires GPU with ~{min_vram:g} GB VRAM and no local GPU memory budget was detected. "
                    "Use a cloud GPU / cloud notebook or a hosted/commercial API."
                )
                caveats.append(
                    f"Requires GPU with ~{min_vram:g} GB VRAM (no local GPU memory detected)."
                )
        elif audit.source == "huggingface" and audit.hardware_notes:
            if effective_vram_gb is not None and effective_vram_gb <= 8.0:
                hardware_fit = "tight_local"
                cloud_or_api_fallback = f"Available {memory_label} is {effective_vram_gb} GB — verify quantized weights or fall back to a cloud GPU / hosted API."
            elif effective_vram_gb is None:
                hardware_fit = "needs_cloud_or_api"
                recommended_tier = "cloud_notebook_oss"
                cloud_or_api_fallback = "No local GPU memory detected — run weights on a cloud GPU / cloud notebook or hosted API."

        # CUDA-only check on macOS
        if profile.hardware.os_name == "darwin" and any(
            "cuda-only" in n.lower() or "requires cuda" in n.lower() for n in audit.hardware_notes
        ):
            hardware_fit = "needs_cloud_or_api"
            recommended_tier = "cloud_notebook_oss"
            cloud_or_api_fallback = "CUDA-only stack is unsupported on macOS; run via a cloud GPU / Linux host or hosted API."
            score -= 20.0
            blockers.append("Tool appears CUDA-only, which is unsupported natively on macOS.")

    final_score = round(max(0.0, min(100.0, score)), 1)

    status: CompatibilityStatus
    if blockers or final_score < 40.0:
        status = "incompatible"
    elif caveats or final_score < 72.0:
        status = "compatible_with_caveats"
    else:
        status = "recommended"

    return CompatibilityCheck(
        status=status,
        score=final_score,
        hardware_fit=hardware_fit,
        recommended_tier=recommended_tier,
        cloud_or_api_fallback=cloud_or_api_fallback,
        reasons=reasons,
        caveats=caveats,
        blockers=blockers,
    )
