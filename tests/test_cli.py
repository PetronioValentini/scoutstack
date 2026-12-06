"""Tests for the ScoutStack CLI argument parser and version flag."""

from __future__ import annotations

import pytest

from scoutstack import __version__
from scoutstack.cli import build_parser


def test_cli_parser_defaults_and_http_flags() -> None:
    parser = build_parser()

    defaults = parser.parse_args([])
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
