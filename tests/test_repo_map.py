"""Guard tests: docs/MAP.md must stay in sync with the repo."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MAP_PATH = REPO_ROOT / "docs" / "MAP.md"
PACKAGE = REPO_ROOT / "triage"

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


def _modules() -> list[Path]:
    return sorted(path for path in PACKAGE.glob("*.py") if path.name != "__init__.py")


def test_map_paths_exist() -> None:
    missing = [
        token
        for token in _backticked_tokens(_map_text())
        if _looks_like_repo_path(token)
        and not (REPO_ROOT / _strip_suffix(token)).exists()
    ]
    assert not missing, f"broken paths in docs/MAP.md: {missing} — update docs/MAP.md"


def test_map_lists_every_module() -> None:
    tokens = set(_backticked_tokens(_map_text()))
    missing = [
        f"triage/{path.name}"
        for path in _modules()
        if f"triage/{path.name}" not in tokens
    ]
    assert not missing, (
        f"modules missing from docs/MAP.md: {missing} — update docs/MAP.md"
    )


def test_map_lists_every_command() -> None:
    text = _map_text()
    missing = [
        f"python -m triage.{path.stem}"
        for path in _modules()
        if 'if __name__ == "__main__":' in path.read_text(encoding="utf-8")
        and f"`python -m triage.{path.stem}" not in text
    ]
    assert not missing, (
        f"commands missing from docs/MAP.md: {missing} — update docs/MAP.md"
    )
