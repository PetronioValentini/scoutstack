"""Tests for the ScoutStack CLI parser, `install-skills`, and `doctor` subcommands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scoutstack import __version__
from scoutstack.cli import build_parser, install_skills, main


def test_cli_parser_defaults_and_http_flags() -> None:
    parser = build_parser()

    defaults = parser.parse_args([])
    assert defaults.command is None
    assert defaults.transport == "stdio"
    assert defaults.host == "127.0.0.1"
    assert defaults.port == 8000

    http_args = parser.parse_args(["--transport", "http", "--host", "0.0.0.0", "--port", "9090"])
    assert http_args.transport == "http"
    assert http_args.host == "0.0.0.0"
    assert http_args.port == 9090


def test_cli_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    parser = build_parser()
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["--version"])
    assert exc.value.code == 0
    captured = capsys.readouterr()
    assert f"scoutstack {__version__}" in captured.out


def test_install_skills_copies_and_skips_without_force(tmp_path: Path) -> None:
    first = install_skills(target="claude", base_dir=tmp_path, force=False)
    assert len(first) == 2
    assert all(item["status"] == "installed" for item in first)
    assert (tmp_path / ".claude" / "skills" / "scoutstack-radar" / "SKILL.md").is_file()
    assert (tmp_path / ".claude" / "skills" / "scoutstack-architect" / "SKILL.md").is_file()

    # Second run without --force skips existing files
    second = install_skills(target="claude", base_dir=tmp_path, force=False)
    assert all(item["status"] == "skipped" for item in second)

    # With --force updates cleanly
    third = install_skills(target="claude", base_dir=tmp_path, force=True)
    assert all(item["status"] == "updated" for item in third)


def test_cli_install_skills_custom_dir_and_doctor_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    custom = tmp_path / "my-skills"
    rc = main(["install-skills", "--dir", str(custom)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "scoutstack-radar" in out
    assert "scoutstack-architect" in out
    assert (custom / "scoutstack-radar" / "SKILL.md").is_file()

    monkeypatch.setenv("SCOUTSTACK_CACHE_DB", str(tmp_path / "doctor.db"))
    rc_doc = main(
        ["doctor", "--path", str(Path(__file__).resolve().parents[1]), "--no-gpu", "--json"]
    )
    assert rc_doc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["version"] == __version__
    assert "scoutstack-radar" in payload["bundled_skills"]
    assert "scoutstack-architect" in payload["bundled_skills"]
    assert "python" in payload["project"]["languages"]


def test_install_skills_force_fresh_install_reports_installed(tmp_path: Path) -> None:
    actions = install_skills(target="agents", base_dir=tmp_path, force=True)
    assert len(actions) == 2
    assert all(item["status"] == "installed" for item in actions)


def test_cli_doctor_text_mode_and_error_handling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from scoutstack.cli import _format_doctor_text, collect_doctor_report

    monkeypatch.setenv("SCOUTSTACK_CACHE_DB", str(tmp_path / "doctor.db"))
    rc_text = main(["doctor", "--path", str(tmp_path), "--no-gpu"])
    assert rc_text == 0
    text_out = capsys.readouterr().out
    assert f"ScoutStack v{__version__} -- Environment Doctor" in text_out
    assert "\u2014" not in text_out

    report = collect_doctor_report(str(tmp_path), probe_gpu=False)
    report.hardware.ram_gb = None
    formatted = _format_doctor_text(report)
    assert "System RAM     : unknown\n" in formatted
    assert "unknown GB" not in formatted

    rc_missing = main(["doctor", "--path", str(tmp_path / "does-not-exist"), "--no-gpu"])
    assert rc_missing == 1
    err_out = capsys.readouterr().err
    assert "Error:" in err_out
