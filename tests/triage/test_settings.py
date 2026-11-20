from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from triage.settings import Settings, normalize_postgres_dsn

if TYPE_CHECKING:
    from pathlib import Path


def test_missing_secrets_file(tmp_path: Path) -> None:
    settings = Settings.load(tmp_path / "missing.env")
    assert settings.openrouter_api_key is None
    assert settings.postgres_dsn is None


def test_reads_secrets(tmp_path: Path) -> None:
    secrets = tmp_path / ".env"
    secrets.write_text(
        "LLM_TRIAGE_EVAL_OPENROUTER_API_KEY=key\nCONTEXT7_API_KEY=\n",
        encoding="utf-8",
    )
    settings = Settings.load(secrets)
    assert settings.openrouter_api_key == "key"
    assert settings.context7_api_key is None


def test_require_names_the_missing_key(tmp_path: Path) -> None:
    settings = Settings.load(tmp_path / "missing.env")
    with pytest.raises(RuntimeError, match="CONTEXT7_API_KEY"):
        settings.require("context7_api_key", "CONTEXT7_API_KEY")


@pytest.mark.parametrize(
    ("dsn", "expected"),
    [
        ("postgresql://u@h/db", "postgresql+psycopg://u@h/db"),
        ("postgres://u@h/db", "postgresql+psycopg://u@h/db"),
        ("postgresql+psycopg://u@h/db", "postgresql+psycopg://u@h/db"),
    ],
)
def test_normalize_postgres_dsn(dsn: str, expected: str) -> None:
    assert normalize_postgres_dsn(dsn) == expected
