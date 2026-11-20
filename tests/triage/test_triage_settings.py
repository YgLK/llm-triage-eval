from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from triage.settings import (
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_OPENROUTER_BASE_URL,
    Settings,
    normalize_postgres_dsn,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_defaults_without_files(tmp_path: Path) -> None:
    settings = Settings.load(tmp_path / "missing.toml", tmp_path / "missing.env")
    assert settings.openrouter_base_url == DEFAULT_OPENROUTER_BASE_URL
    assert settings.embedding_model == DEFAULT_EMBEDDING_MODEL
    assert settings.openrouter_api_key is None


def test_reads_config_and_secrets(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        '[paths]\nlog_dir = "logs"\n\n[runtime]\n'
        'openrouter_base_url = "https://example.test/v1"\nchat_model = "unused"\n',
        encoding="utf-8",
    )
    secrets = tmp_path / ".env"
    secrets.write_text(
        "LLM_TRIAGE_EVAL_OPENROUTER_API_KEY=key\nCONTEXT7_API_KEY=\n",
        encoding="utf-8",
    )
    settings = Settings.load(config, secrets)
    assert settings.openrouter_base_url == "https://example.test/v1"
    assert settings.embedding_model == DEFAULT_EMBEDDING_MODEL
    assert settings.openrouter_api_key == "key"
    assert settings.context7_api_key is None


def test_require_names_the_missing_key(tmp_path: Path) -> None:
    settings = Settings.load(tmp_path / "missing.toml", tmp_path / "missing.env")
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
