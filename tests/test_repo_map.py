"""Guard tests: docs/MAP.md must stay in sync with the repo."""

from __future__ import annotations

import argparse
import re
import typing
from pathlib import Path

from llm_triage_eval.cli.handlers import build_parser
from llm_triage_eval.runtime.schemas import GraphStreamEventKind

REPO_ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = REPO_ROOT / "docs" / "MAP.md"

_BACKTICK_TOKEN = re.compile(r"`([^`]+)`")
_PATH_LIKE = re.compile(r"^(?P<path>.+?)(?:::\w+|:\d+)?$")


def _map_text() -> str:
    return MAP_PATH.read_text(encoding="utf-8")


def _backticked_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for span in _BACKTICK_TOKEN.findall(text):
        tokens.extend(span.split())
    return tokens


def _looks_like_repo_path(token: str) -> bool:
    if token.startswith("-"):
        return False
    return "/" in token or token.endswith((".py", ".md", ".toml"))


def _strip_suffix(token: str) -> str:
    match = _PATH_LIKE.match(token)
    assert match is not None
    return str(match.group("path"))


def _cli_subcommand_names() -> set[str]:
    parser = build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    raise AssertionError("no subparsers action on CLI parser")


def test_map_paths_exist() -> None:
    missing = [
        token
        for token in _backticked_tokens(_map_text())
        if _looks_like_repo_path(token)
        and not (REPO_ROOT / _strip_suffix(token)).exists()
    ]
    assert not missing, f"broken paths in docs/MAP.md: {missing} — update docs/MAP.md"


def test_map_lists_every_cli_subcommand() -> None:
    text = _map_text()
    missing = [name for name in _cli_subcommand_names() if f"`{name}`" not in text]
    assert not missing, (
        f"CLI subcommands missing from docs/MAP.md: {missing} — update docs/MAP.md"
    )


def test_map_lists_every_stream_event_kind() -> None:
    text = _map_text()
    missing = [
        kind
        for kind in typing.get_args(GraphStreamEventKind)
        if f"`{kind}`" not in text
    ]
    assert not missing, (
        f"stream event kinds missing from docs/MAP.md: {missing} — update docs/MAP.md"
    )
