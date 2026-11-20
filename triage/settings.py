"""Local settings: secrets from `.env` and model endpoints from the TOML config.

Both files are optional. Missing keys fall back to the defaults below, and a
missing secret only fails when the code that needs it runs.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

SECRETS_FILE = Path(".env")
CONFIG_FILE = Path("llm_triage_eval.toml")

DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_EMBEDDING_MODEL = "openai/text-embedding-3-small"

OPENROUTER_API_KEY = "LLM_TRIAGE_EVAL_OPENROUTER_API_KEY"
POSTGRES_DSN = "LLM_TRIAGE_EVAL_POSTGRES_DSN"
CONTEXT7_API_KEY = "CONTEXT7_API_KEY"


def read_dotenv(path: Path = SECRETS_FILE) -> dict[str, str]:
    if not path.exists():
        return {}
    return {
        key: value for key, value in dotenv_values(path).items() if value is not None
    }


def read_config(path: Path = CONFIG_FILE) -> dict[str, Any]:
    """Return the `[runtime]` table of the TOML config, or `{}` without one."""
    if not path.exists():
        return {}
    with path.open("rb") as handle:
        runtime = tomllib.load(handle).get("runtime", {})
    if not isinstance(runtime, dict):
        raise TypeError(f"[runtime] in {path} must be a table")
    return runtime


@dataclass(frozen=True)
class Settings:
    openrouter_base_url: str
    embedding_model: str
    openrouter_api_key: str | None
    postgres_dsn: str | None
    context7_api_key: str | None

    @classmethod
    def load(
        cls, config_path: Path = CONFIG_FILE, secrets_path: Path = SECRETS_FILE
    ) -> Settings:
        runtime = read_config(config_path)
        secrets = read_dotenv(secrets_path)
        return cls(
            openrouter_base_url=str(
                runtime.get("openrouter_base_url", DEFAULT_OPENROUTER_BASE_URL)
            ),
            embedding_model=str(
                runtime.get("embedding_model", DEFAULT_EMBEDDING_MODEL)
            ),
            openrouter_api_key=secrets.get(OPENROUTER_API_KEY) or None,
            postgres_dsn=secrets.get(POSTGRES_DSN) or None,
            context7_api_key=secrets.get(CONTEXT7_API_KEY) or None,
        )

    def require(self, field: str, key: str) -> str:
        value = getattr(self, field)
        if not value:
            raise RuntimeError(f"{key} is not set in {SECRETS_FILE}")
        return str(value)


def normalize_postgres_dsn(dsn: str) -> str:
    """Point a plain Postgres URL at the psycopg 3 driver SQLAlchemy needs."""
    for prefix in ("postgresql://", "postgres://"):
        if dsn.startswith(prefix):
            return "postgresql+psycopg://" + dsn.removeprefix(prefix)
    return dsn
