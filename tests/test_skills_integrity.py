"""CI integrity guards for bundled Agent Skills (single source, frontmatter, anti-anchoring bias)."""

from __future__ import annotations

import re
from pathlib import Path

from scoutstack.server import _resolve_skills_dir

ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = ROOT / "skills"
SCORING_FILE = ROOT / "src" / "scoutstack" / "core" / "scoring.py"

# Market tool/product names that must NOT be hardcoded in Skills or scoring messages
_ANCHORED_PRODUCT_NAMES = (
    "tripo",
    "meshy",
    "hyper3d",
    "elevenlabs",
    "drogon",
    "fastapi",
    "godot",
    "unreal",
    "unity",
    "three.js",
    "babylon.js",
    "blender",
    "context7",
    "supabase",
    "figma",
    "trellis",
    "colab",
)


def test_single_skills_source_of_truth_resolves_cleanly() -> None:
    resolved = _resolve_skills_dir()
    assert resolved.is_dir()
    skill_names = sorted(p.name for p in resolved.iterdir() if p.is_dir())
    assert {"scoutstack-radar", "scoutstack-architect"}.issubset(skill_names)
    # Ensure no duplicate copy exists under src/scoutstack/skills in git checkout
    assert not (ROOT / "src" / "scoutstack" / "skills").exists()


def test_skills_and_scoring_have_valid_frontmatter_and_no_anchoring_bias() -> None:
    for skill_dir in sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir()):
        content = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        fm_match = re.match(r"^---\r?\n(.*?)\r?\n---", content, re.DOTALL)
        assert fm_match is not None, f"Missing YAML frontmatter in {skill_dir.name}/SKILL.md"
        frontmatter = fm_match.group(1)
        assert f"name: {skill_dir.name}" in frontmatter
        assert "description:" in frontmatter

        lower_body = content.lower()
        for forbidden in _ANCHORED_PRODUCT_NAMES:
            assert not re.search(rf"(?:^|[^a-z0-9]){re.escape(forbidden)}(?:$|[^a-z0-9])", lower_body), (
                f"Anchored tool name {forbidden!r} found in {skill_dir.name}/SKILL.md"
            )

    scoring_text = SCORING_FILE.read_text(encoding="utf-8").lower()
    assert "google colab" not in scoring_text
